"""
Bond Positions endpoints.

POST   /api/positions                  — Save a position (from ticket window)
GET    /api/positions                  — List positions (optional ?portfolio= filter)
DELETE /api/positions/{id}             — Delete a position
POST   /api/positions/upload-csv       — Bulk import from CSV file
GET    /api/positions/csv-template     — Download a blank CSV template
POST   /api/positions/load-ticker      — Fetch NPORT-P from SEC EDGAR, load into PostgreSQL
                                         (streams Server-Sent Events for live progress)
POST   /api/positions/reprice          — Batch reprice all positions in a portfolio
"""

from __future__ import annotations
import asyncio
import csv
import io
import json
import logging
import threading
from queue import Queue as SyncQueue
from datetime import date as pydate, datetime
from typing import Optional

import asyncpg
import QuantLib as ql
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from db.postgres import get_conn
from db.clickhouse import ch_execute

router = APIRouter()
logger = logging.getLogger(__name__)


# ─── QuantLib helpers (shared with bonds.py logic) ───────────────────────────

_DAY_COUNTS = {
    "ActualActual":     ql.ActualActual(ql.ActualActual.Bond),
    "Actual360":        ql.Actual360(),
    "Actual365":        ql.Actual365Fixed(),
    "Thirty360":        ql.Thirty360(ql.Thirty360.BondBasis),
    "SimpleDayCounter": ql.SimpleDayCounter(),
}

_FREQUENCIES = {
    "Annual":     ql.Annual,
    "Semiannual": ql.Semiannual,
    "Quarterly":  ql.Quarterly,
    "Monthly":    ql.Monthly,
}

_CONVENTIONS = {
    "Unadjusted":        ql.Unadjusted,
    "Following":         ql.Following,
    "ModifiedFollowing": ql.ModifiedFollowing,
    "Preceding":         ql.Preceding,
}


def _ql(d) -> ql.Date:
    """Convert a date string or Python date to a ql.Date."""
    if isinstance(d, ql.Date):
        return d
    if not isinstance(d, pydate):
        d = pydate.fromisoformat(str(d)[:10])
    return ql.Date(d.day, d.month, d.year)


def _flat_curve(rate: float, ref: ql.Date, dc: ql.DayCounter) -> ql.YieldTermStructureHandle:
    return ql.YieldTermStructureHandle(
        ql.FlatForward(ref, ql.QuoteHandle(ql.SimpleQuote(rate)), dc)
    )


def _price_position(pos: dict, today_str: str, yield_override: Optional[float]) -> dict:
    """
    Price one position row (from v_positions_detail) with QuantLib.

    Returns a flat dict with analytics + position-level NPV / DV01.
    Sets result["error"] to a non-None string on failure.
    """
    result: dict = {
        "position_id":      pos["position_id"],
        "bond_id":          pos["bond_id"],
        "label":            pos.get("label") or f"Bond #{pos['bond_id']}",
        "cusip":            pos.get("cusip") or "",
        "isin":             pos.get("isin")  or "",
        "bond_type":        pos["bond_type"],
        "maturity_date":    str(pos["maturity_date"])[:10],
        "quantity":         float(pos["quantity"]),
        "face_amount":      float(pos["face_amount"]),
        "coupon_rate":      float(pos.get("coupon_rate") or pos.get("real_coupon_rate") or 0),
        "error":            None,
    }

    try:
        bond_type   = pos["bond_type"]
        today       = _ql(today_str)
        maturity    = _ql(pos["maturity_date"])
        issue       = _ql(pos["issue_date"])
        face        = float(pos["face_amount"])
        redemption  = float(pos["redemption"])
        settle_days = int(pos["settlement_days"])
        qty         = float(pos["quantity"])

        if maturity <= today:
            result["error"] = "Matured"
            return result

        # ── Fixed-rate bond ────────────────────────────────────────────────
        if bond_type == "fixed":
            dc   = _DAY_COUNTS.get(pos["day_count"] or "ActualActual",
                                   ql.ActualActual(ql.ActualActual.Bond))
            freq = _FREQUENCIES.get(pos["frequency"] or "Semiannual", ql.Semiannual)
            conv = _CONVENTIONS.get(pos["business_day_convention"] or "ModifiedFollowing",
                                    ql.ModifiedFollowing)
            coupon = float(pos["coupon_rate"])

            schedule = ql.Schedule(
                issue, maturity, ql.Period(freq), ql.TARGET(),
                conv, conv, ql.DateGeneration.Backward, False,
            )
            bond = ql.FixedRateBond(
                settle_days, face, schedule, [coupon], dc, conv, redemption, issue,
            )

            # Rate: yield_override > position flat_rate > coupon_rate
            flat_rate = yield_override
            if flat_rate is None:
                flat_rate = float(pos["flat_rate"]) if pos.get("flat_rate") is not None else coupon

            ql.Settings.instance().evaluationDate = today
            bond.setPricingEngine(ql.DiscountingBondEngine(_flat_curve(flat_rate, today, dc)))

            clean   = bond.cleanPrice()
            dirty   = bond.dirtyPrice()
            accrued = bond.accruedAmount()
            npv_bond = bond.NPV()
            ytm     = bond.bondYield(dc, ql.Compounded, freq)
            mod_dur = ql.BondFunctions.duration(bond, ytm, dc, ql.Compounded, freq, ql.Duration.Modified)
            convex  = ql.BondFunctions.convexity(bond, ytm, dc, ql.Compounded, freq)

        # ── Zero-coupon bond ───────────────────────────────────────────────
        elif bond_type == "zero":
            dc = ql.Actual365Fixed()
            bond = ql.ZeroCouponBond(
                settle_days, ql.TARGET(), face, maturity,
                ql.Following, redemption, issue,
            )
            flat_rate = yield_override
            if flat_rate is None:
                flat_rate = float(pos["flat_rate"]) if pos.get("flat_rate") is not None else 0.04

            ql.Settings.instance().evaluationDate = today
            bond.setPricingEngine(ql.DiscountingBondEngine(_flat_curve(flat_rate, today, dc)))

            clean   = bond.cleanPrice()
            dirty   = bond.dirtyPrice()
            accrued = bond.accruedAmount()
            npv_bond = bond.NPV()
            ytm     = bond.bondYield(dc, ql.Compounded, ql.Annual)
            mod_dur = ql.BondFunctions.duration(bond, ytm, dc, ql.Compounded, ql.Annual, ql.Duration.Modified)
            convex  = ql.BondFunctions.convexity(bond, ytm, dc, ql.Compounded, ql.Annual)

        # ── TIPS ───────────────────────────────────────────────────────────
        elif bond_type == "tips":
            dc          = ql.ActualActual(ql.ActualActual.Bond)
            obs_lag_mo  = int(pos.get("observation_lag_months") or 3)
            obs_lag     = ql.Period(obs_lag_mo, ql.Months)
            base_cpi    = float(pos.get("base_cpi") or 0)
            current_cpi = float(pos.get("current_cpi") or base_cpi or 1)
            infl_rate   = float(pos.get("flat_inflation_rate") or 0.025)
            real_coupon = float(pos["real_coupon_rate"])
            calendar    = ql.UnitedStates(ql.UnitedStates.GovernmentBond)

            if base_cpi <= 0:
                result["error"] = "base_cpi missing — cannot price TIPS"
                return result

            ql.Settings.instance().evaluationDate = today

            # Build flat zero-inflation curve
            b_m, b_y = today.month() - obs_lag_mo, today.year()
            while b_m <= 0:
                b_m += 12; b_y -= 1
            base_date = ql.Date(1, b_m, b_y)
            end_date  = today + ql.Period(50, ql.Years)
            zic = ql.ZeroInflationCurve(
                today, [base_date, end_date], [infl_rate, infl_rate],
                ql.Monthly, ql.Actual365Fixed(),
            )
            zic.enableExtrapolation()
            zic_h = ql.ZeroInflationTermStructureHandle(zic)

            ql.IndexManager.instance().clearHistories()
            cpi_idx = ql.USCPI(zic_h)

            # Add fixings from issue back to today
            fix_dc = ql.Actual365Fixed()
            s_m, s_y = issue.month() - obs_lag_mo, issue.year()
            while s_m <= 0:
                s_m += 12; s_y -= 1
            anchor = ql.Date(1, s_m, s_y)
            e_m, e_y = today.month() - obs_lag_mo + 1, today.year()
            while e_m <= 0:
                e_m += 12; e_y -= 1
            end_fix = ql.Date(1, e_m, e_y)
            y, m = anchor.year(), anchor.month()
            while True:
                d = ql.Date(1, m, y)
                if d > end_fix:
                    break
                yrs = fix_dc.yearFraction(anchor, d)
                cpi_idx.addFixing(d, base_cpi * ((1 + infl_rate) ** yrs), True)
                m += 1
                if m > 12:
                    m, y = 1, y + 1
            cpi_idx.addFixing(end_fix, current_cpi, True)

            schedule = ql.Schedule(
                issue, maturity, ql.Period(ql.Semiannual), calendar,
                ql.Unadjusted, ql.Unadjusted, ql.DateGeneration.Backward, False,
            )
            bond = ql.CPIBond(
                settle_days, face, False,
                base_cpi, obs_lag, cpi_idx, ql.CPI.Linear,
                schedule, [real_coupon], dc, ql.ModifiedFollowing, issue,
            )

            real_rate = yield_override
            if real_rate is None:
                real_rate = float(pos["real_discount_rate"]) \
                    if pos.get("real_discount_rate") is not None else real_coupon
            nominal_rate = real_rate + infl_rate
            bond.setPricingEngine(ql.DiscountingBondEngine(_flat_curve(nominal_rate, today, dc)))

            index_ratio = current_cpi / base_cpi
            clean   = bond.cleanPrice()
            dirty   = bond.dirtyPrice()
            accrued = bond.accruedAmount()
            npv_bond = bond.NPV()
            ytm     = bond.bondYield(dc, ql.Compounded, ql.Semiannual)
            mod_dur = ql.BondFunctions.duration(bond, ytm, dc, ql.Compounded, ql.Semiannual, ql.Duration.Modified)
            convex  = ql.BondFunctions.convexity(bond, ytm, dc, ql.Compounded, ql.Semiannual)
            result["index_ratio"] = round(index_ratio, 6)

        else:
            result["error"] = f"Unknown bond_type '{bond_type}'"
            return result

        # ── Position-level aggregates ──────────────────────────────────────
        # qty = total face value held (e.g. 34,859,900 USD)
        # face = per-bond denomination (e.g. 100)
        # NPV of holding = dirty_price/100 * qty
        # DV01 of holding = mod_dur * NPV / 10000
        npv_holding  = dirty * qty / 100.0
        dv01_holding = mod_dur * npv_holding / 10_000.0

        result.update({
            "clean_price":       round(clean,           6),
            "dirty_price":       round(dirty,           6),
            "accrued_interest":  round(accrued,         6),
            "ytm":               round(ytm,             8),
            "modified_duration": round(mod_dur,         6),
            "convexity":         round(convex,          6),
            "npv":               round(npv_holding,     2),
            "dv01":              round(dv01_holding,    2),
        })

    except Exception as exc:
        result["error"] = str(exc)

    return result


# ─── Pydantic models ─────────────────────────────────────────────────────────

class SavePositionRequest(BaseModel):
    # ── Bond definition fields ──
    bond_type: str = Field(..., pattern="^(fixed|zero|tips)$")
    label: Optional[str] = None
    isin: Optional[str] = None
    cusip: Optional[str] = None
    ticker: Optional[str] = None
    issue_date: str
    maturity: str                    # alias for maturity_date; matches BondPricer form field
    face_amount: float = 100.0
    redemption: float = 100.0
    settlement_days: int = 2
    calendar: str = "TARGET"
    # Fixed-rate
    coupon_rate: Optional[float] = None
    frequency: Optional[str] = None
    day_count: Optional[str] = None
    business_day_convention: Optional[str] = None
    # TIPS
    real_coupon_rate: Optional[float] = None
    base_cpi: Optional[float] = None
    observation_lag_months: Optional[int] = None
    bond_notes: Optional[str] = None

    # ── Position fields ──
    portfolio_name: str = "default"
    position_date: Optional[str] = None      # ISO date string; defaults to today
    quantity: float
    pricing_mode: str = "rate"
    flat_rate: Optional[float] = None
    purchase_date: Optional[str] = None
    purchase_clean_price: Optional[float] = None
    purchase_real_clean_price: Optional[float] = None
    purchase_inflation_factor: Optional[float] = None
    current_cpi: Optional[float] = None
    flat_inflation_rate: Optional[float] = None
    real_discount_rate: Optional[float] = None
    position_notes: Optional[str] = None


class PositionResponse(BaseModel):
    bond_id: int
    position_id: int


# ─── CSV column order (template + upload parser) ──────────────────────────────

CSV_COLUMNS = [
    "bond_type","label","isin","cusip","ticker",
    "issue_date","maturity_date","face_amount","redemption","settlement_days",
    "coupon_rate","frequency","day_count","business_day_convention",
    "real_coupon_rate","base_cpi","observation_lag_months",
    "portfolio_name","position_date","quantity",
    "pricing_mode","flat_rate",
    "purchase_date","purchase_clean_price",
    "purchase_real_clean_price","purchase_inflation_factor",
    "current_cpi","flat_inflation_rate","real_discount_rate","notes",
]


def _row_to_bond_position(row: dict) -> tuple[dict, dict]:
    """Convert a flat CSV / dict row into (bond_jsonb, position_jsonb) dicts."""
    def _float(v): return float(v) if v not in (None, "") else None
    def _int(v):   return int(v)   if v not in (None, "") else None
    def _str(v):   return str(v)   if v not in (None, "")  else None

    bond = {
        "bond_type":               row.get("bond_type", "").strip(),
        "label":                   _str(row.get("label")),
        "isin":                    _str(row.get("isin")),
        "cusip":                   _str(row.get("cusip")),
        "ticker":                  _str(row.get("ticker")),
        "issue_date":              row.get("issue_date"),
        "maturity_date":           row.get("maturity_date") or row.get("maturity"),
        "face_amount":             _float(row.get("face_amount")) or 100.0,
        "redemption":              _float(row.get("redemption")) or 100.0,
        "settlement_days":         _int(row.get("settlement_days")) or 2,
        "calendar":                _str(row.get("calendar")) or "TARGET",
        "coupon_rate":             _float(row.get("coupon_rate")),
        "frequency":               _str(row.get("frequency")),
        "day_count":               _str(row.get("day_count")),
        "business_day_convention": _str(row.get("business_day_convention")),
        "real_coupon_rate":        _float(row.get("real_coupon_rate")),
        "base_cpi":                _float(row.get("base_cpi")),
        "observation_lag_months":  _int(row.get("observation_lag_months")),
        "notes":                   _str(row.get("bond_notes")),
    }

    position = {
        "portfolio_name":               _str(row.get("portfolio_name")) or "default",
        "position_date":                _str(row.get("position_date")),
        "quantity":                     _float(row.get("quantity")),
        "pricing_mode":                 _str(row.get("pricing_mode")) or "rate",
        "flat_rate":                    _float(row.get("flat_rate")),
        "purchase_date":                _str(row.get("purchase_date")),
        "purchase_clean_price":         _float(row.get("purchase_clean_price")),
        "purchase_real_clean_price":    _float(row.get("purchase_real_clean_price")),
        "purchase_inflation_factor":    _float(row.get("purchase_inflation_factor")),
        "current_cpi":                  _float(row.get("current_cpi")),
        "flat_inflation_rate":          _float(row.get("flat_inflation_rate")),
        "real_discount_rate":           _float(row.get("real_discount_rate")),
        "notes":                        _str(row.get("notes") or row.get("position_notes")),
    }

    return bond, position


# ─── Endpoints ───────────────────────────────────────────────────────────────

@router.post("", response_model=PositionResponse, summary="Save a bond position")
async def save_position(
    req: SavePositionRequest,
    conn: asyncpg.Connection = Depends(get_conn),
):
    """
    Save a bond position from the ticket window.
    Automatically reuses an existing bond_definition if the same ISIN or CUSIP
    already exists; otherwise creates a new one.
    """
    bond_data = {
        "bond_type":               req.bond_type,
        "label":                   req.label,
        "isin":                    req.isin,
        "cusip":                   req.cusip,
        "ticker":                  req.ticker,
        "issue_date":              req.issue_date,
        "maturity_date":           req.maturity,
        "face_amount":             req.face_amount,
        "redemption":              req.redemption,
        "settlement_days":         req.settlement_days,
        "calendar":                req.calendar,
        "coupon_rate":             req.coupon_rate,
        "frequency":               req.frequency,
        "day_count":               req.day_count,
        "business_day_convention": req.business_day_convention,
        "real_coupon_rate":        req.real_coupon_rate,
        "base_cpi":                req.base_cpi,
        "observation_lag_months":  req.observation_lag_months,
        "notes":                   req.bond_notes,
    }
    pos_data = {
        "portfolio_name":               req.portfolio_name,
        "position_date":                req.position_date or date.today().isoformat(),
        "quantity":                     req.quantity,
        "pricing_mode":                 req.pricing_mode,
        "flat_rate":                    req.flat_rate,
        "purchase_date":                req.purchase_date,
        "purchase_clean_price":         req.purchase_clean_price,
        "purchase_real_clean_price":    req.purchase_real_clean_price,
        "purchase_inflation_factor":    req.purchase_inflation_factor,
        "current_cpi":                  req.current_cpi,
        "flat_inflation_rate":          req.flat_inflation_rate,
        "real_discount_rate":           req.real_discount_rate,
        "notes":                        req.position_notes,
    }

    try:
        row = await conn.fetchrow(
            "SELECT out_bond_id, out_position_id "
            "FROM quant.fn_save_bond_position($1::jsonb, $2::jsonb)",
            json.dumps(bond_data),
            json.dumps(pos_data),
        )
        return PositionResponse(bond_id=row["out_bond_id"], position_id=row["out_position_id"])
    except Exception as exc:
        logger.error("save_position failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("", summary="List bond positions")
async def list_positions(
    portfolio: Optional[str] = Query(None, description="Filter by portfolio name"),
    conn: asyncpg.Connection = Depends(get_conn),
):
    """Return positions from v_positions_detail, optionally filtered by portfolio."""
    try:
        if portfolio:
            rows = await conn.fetch(
                "SELECT * FROM quant.v_positions_detail WHERE portfolio_name = $1 "
                "ORDER BY position_date DESC, position_id DESC",
                portfolio,
            )
        else:
            rows = await conn.fetch(
                "SELECT * FROM quant.v_positions_detail "
                "ORDER BY portfolio_name, position_date DESC, position_id DESC"
            )
        return [dict(r) for r in rows]
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.delete("/{position_id}", summary="Delete a bond position")
async def delete_position(
    position_id: int,
    conn: asyncpg.Connection = Depends(get_conn),
):
    try:
        result = await conn.execute(
            "DELETE FROM quant.bond_positions WHERE position_id = $1",
            position_id,
        )
        if result == "DELETE 0":
            raise HTTPException(status_code=404, detail="Position not found")
        return {"deleted": position_id}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/csv-template", summary="Download blank CSV template")
async def csv_template():
    """Return a CSV file with column headers and one example row."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerow({
        "bond_type": "fixed", "label": "UST 4.5% Jan-2029",
        "isin": "US912810TM07", "cusip": "912810TM0", "ticker": "",
        "issue_date": "2024-01-15", "maturity_date": "2029-01-15",
        "face_amount": "1000000", "redemption": "100", "settlement_days": "2",
        "coupon_rate": "0.045", "frequency": "Semiannual",
        "day_count": "ActualActual", "business_day_convention": "ModifiedFollowing",
        "real_coupon_rate": "", "base_cpi": "", "observation_lag_months": "",
        "portfolio_name": "default", "position_date": date.today().isoformat(),
        "quantity": "1000000",
        "pricing_mode": "rate", "flat_rate": "0.04",
        "purchase_date": "", "purchase_clean_price": "",
        "purchase_real_clean_price": "", "purchase_inflation_factor": "",
        "current_cpi": "", "flat_inflation_rate": "", "real_discount_rate": "",
        "notes": "",
    })
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=bond_positions_template.csv"},
    )


@router.post("/upload-csv", summary="Bulk import positions from CSV")
async def upload_csv(
    file: UploadFile = File(..., description="CSV file with bond positions"),
    conn: asyncpg.Connection = Depends(get_conn),
):
    """
    Upload a CSV file (must match the template column order).
    Each row is processed with fn_bulk_load_positions.
    Returns a per-row summary with bond_id, position_id, and any errors.
    """
    if not file.filename.endswith(".csv"):
        raise HTTPException(status_code=400, detail="File must be a .csv")

    content = await file.read()
    try:
        text = content.decode("utf-8-sig")   # handle BOM from Excel
    except UnicodeDecodeError:
        text = content.decode("latin-1")

    reader = csv.DictReader(io.StringIO(text))
    rows = list(reader)
    if not rows:
        raise HTTPException(status_code=400, detail="CSV file is empty")

    # Build the JSONB payload for fn_bulk_load_positions
    payload = []
    for row in rows:
        bond, position = _row_to_bond_position(row)
        payload.append({"bond": bond, "position": position})

    try:
        results = await conn.fetch(
            "SELECT row_num, out_bond_id, out_position_id, err "
            "FROM quant.fn_bulk_load_positions($1::jsonb)",
            json.dumps(payload),
        )
        return {
            "total": len(rows),
            "success": sum(1 for r in results if r["err"] is None),
            "errors":  sum(1 for r in results if r["err"] is not None),
            "rows": [dict(r) for r in results],
        }
    except Exception as exc:
        logger.error("upload_csv failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ─── EDGAR ticker load ───────────────────────────────────────────────────────

@router.post("/load-ticker", summary="Fetch NPORT-P from SEC EDGAR and load into PostgreSQL")
async def load_from_ticker(
    ticker:    str           = Query(...,  description="ETF / mutual fund ticker (e.g. VGLT, TLT)"),
    portfolio: Optional[str] = Query(None, description="Portfolio name (defaults to ticker)"),
    enrich_td: bool          = Query(True, description="Enrich CUSIPs with TreasuryDirect issue dates (~0.12 s/bond)"),
    conn: asyncpg.Connection = Depends(get_conn),
):
    """
    Streams **Server-Sent Events** (`text/event-stream`) while the EDGAR pipeline runs.

    Event shapes:

    ```
    data: {"type": "progress", "message": "..."}
    data: {"type": "done",     "ticker": "VGLT", "portfolio": "VGLT",
                               "fund_name": "...", "report_date": "YYYY-MM-DD",
                               "accession": "...", "total": 96,
                               "success": 96, "errors": 0, "skipped": 0}
    data: {"type": "error",    "message": "..."}
    ```

    The pipeline runs in a background thread (all `requests` I/O is sync).
    The DB insert (`fn_bulk_load_positions`) runs in the async context after
    the pipeline completes.

    Upsert behaviour: `fn_bulk_load_positions` matches on (ISIN OR CUSIP) and
    reuses existing `bond_definitions` rows, so re-loading the same ticker
    updates positions without duplicating bond definitions.
    """
    from services.edgar import fetch_nport_positions

    ticker_up = ticker.strip().upper()
    pf        = (portfolio or ticker_up).strip()
    sync_q: SyncQueue = SyncQueue()

    # ── Pipeline thread ───────────────────────────────────────────────────────
    def _run_pipeline():
        def log(msg: str):
            sync_q.put(("progress", msg))
        try:
            result = fetch_nport_positions(ticker_up, pf, enrich_td, log)
            sync_q.put(("pipeline_done", result))
        except Exception as exc:
            sync_q.put(("error", str(exc)))

    threading.Thread(target=_run_pipeline, daemon=True).start()

    # ── SSE generator ─────────────────────────────────────────────────────────
    async def event_stream():
        loop = asyncio.get_event_loop()
        while True:
            kind, data = await loop.run_in_executor(None, sync_q.get)

            if kind == "progress":
                yield f"data: {json.dumps({'type': 'progress', 'message': data})}\n\n"

            elif kind == "error":
                yield f"data: {json.dumps({'type': 'error', 'message': data})}\n\n"
                return

            elif kind == "pipeline_done":
                result = data
                rows   = result["rows"]
                n      = len(rows)
                yield f"data: {json.dumps({'type': 'progress', 'message': f'Saving {n} bonds to PostgreSQL ...'})}\n\n"

                try:
                    if rows:
                        payload = []
                        for row in rows:
                            bond, pos = _row_to_bond_position(row)
                            payload.append({"bond": bond, "position": pos})
                        db_res = await conn.fetch(
                            "SELECT row_num, out_bond_id, out_position_id, err "
                            "FROM quant.fn_bulk_load_positions($1::jsonb)",
                            json.dumps(payload),
                        )
                        success = sum(1 for r in db_res if r["err"] is None)
                        errors  = sum(1 for r in db_res if r["err"] is not None)
                    else:
                        success, errors = 0, 0

                    logger.info(
                        "load_ticker %s -> portfolio=%s | %s | loaded %d/%d",
                        ticker_up, pf, result["report_date"], success, n,
                    )
                    done_payload = {
                        "type":        "done",
                        "ticker":      ticker_up,
                        "portfolio":   pf,
                        "fund_name":   result["fund_name"],
                        "report_date": result["report_date"],
                        "accession":   result["accession"],
                        "total":       n,
                        "success":     success,
                        "errors":      errors,
                        "skipped":     result["skipped"],
                    }
                    yield f"data: {json.dumps(done_payload)}\n\n"

                except Exception as exc:
                    logger.error("load_ticker DB insert failed: %s", exc)
                    yield f"data: {json.dumps({'type': 'error', 'message': f'DB insert failed: {exc}'})}\n\n"

                return

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ─── Batch repricing ─────────────────────────────────────────────────────────

def _to_ch_bond_row(pos: dict, res: dict, portfolio: str, price_dt: pydate) -> dict:
    """
    Map one (position-detail row, pricing result) pair to a
    quant.bond_price_history insert dict.
    Omitting priced_at — ClickHouse DEFAULT now() fills it in, which ensures
    the newest run always wins the ReplacingMergeTree deduplication.
    """
    def _f(v): return float(v) if v is not None else None

    return {
        "price_date":                price_dt,
        "bond_id":                   res["bond_id"],
        "position_id":               res["position_id"],
        "portfolio_name":            portfolio,
        "bond_type":                 res["bond_type"],
        "bond_label":                res["label"],
        "pricing_mode":              pos.get("pricing_mode") or "rate",
        "curve_snapshot_id":         None,
        "face_amount":               res["face_amount"],
        "quantity":                  res["quantity"],
        "flat_rate":                 _f(pos.get("flat_rate")),
        "purchase_clean_price":      _f(pos.get("purchase_clean_price")),
        "purchase_real_clean_price": _f(pos.get("purchase_real_clean_price")),
        "current_cpi":               _f(pos.get("current_cpi")),
        "flat_inflation_rate":       _f(pos.get("flat_inflation_rate")),
        # Standard analytics
        "npv":                       res["npv"],
        "clean_price":               res["clean_price"],
        "dirty_price":               res["dirty_price"],
        "accrued_interest":          res["accrued_interest"],
        "ytm":                       res.get("ytm"),
        "modified_duration":         res.get("modified_duration"),
        "convexity":                 res.get("convexity"),
        # TIPS-only (None for fixed/zero)
        "index_ratio":               res.get("index_ratio"),
        "inflation_adjusted_principal": None,
        "real_clean_price":          None,
        "real_dirty_price":          None,
        "real_ytm":                  None,
        "projected_final_notional":  None,
    }


@router.post("/reprice", summary="Batch reprice all positions in a portfolio")
async def reprice_portfolio(
    portfolio: str = Query(..., description="Portfolio name"),
    price_date: Optional[str] = Query(None, description="Valuation date (YYYY-MM-DD, default today)"),
    yield_override: Optional[float] = Query(None, description="Override flat discount rate for all bonds"),
    save: bool = Query(True, description="Persist results to ClickHouse history tables"),
    conn: asyncpg.Connection = Depends(get_conn),
):
    """
    Price every active position in *portfolio* using QuantLib, then (by default)
    persist the results to ClickHouse.

    - **price_date** defaults to today if omitted.
    - **yield_override** (decimal, e.g. 0.045) replaces each position's stored
      flat_rate / real_discount_rate — useful for parallel-shift scenario analysis.
    - **save=false** skips the ClickHouse write (good for ad-hoc scenario runs).

    **Upsert semantics**: `bond_price_history` uses `ReplacingMergeTree(priced_at)`
    keyed on `(price_date, bond_id, portfolio_name)`.  Re-running for the same
    valuation date inserts a new row with a later `priced_at`; ClickHouse keeps
    the most recent one on the next background merge, so reads with `FINAL`
    always see the latest run.
    """
    rows = await conn.fetch(
        "SELECT * FROM quant.v_positions_detail WHERE portfolio_name = $1 ORDER BY maturity_date",
        portfolio,
    )
    if not rows:
        raise HTTPException(
            status_code=404,
            detail=f"Portfolio '{portfolio}' not found or has no active positions",
        )

    today_str = price_date or pydate.today().isoformat()
    pos_dicts = [dict(r) for r in rows]

    # QuantLib evaluationDate is global state — must price sequentially
    bond_results = [_price_position(p, today_str, yield_override) for p in pos_dicts]

    valid = [r for r in bond_results if r.get("error") is None]

    total_npv   = sum(r["npv"]  for r in valid)
    total_dv01  = sum(r["dv01"] for r in valid)
    wavg_dur    = (
        sum(r["modified_duration"] * r["npv"] for r in valid) / total_npv
        if total_npv else 0.0
    )
    wavg_convex = (
        sum(r["convexity"] * r["npv"] for r in valid
            if r.get("convexity") is not None) / total_npv
        if total_npv else 0.0
    )
    wavg_ytm    = (
        sum(r["ytm"] * r["npv"] for r in valid) / total_npv
        if total_npv else 0.0
    )

    # ── Persist to ClickHouse ──────────────────────────────────────────────────
    ch_saved = False
    ch_error: Optional[str] = None

    if save:
        price_dt = pydate.fromisoformat(today_str)
        try:
            # 1. Per-bond rows → bond_price_history
            ch_bond_rows = [
                _to_ch_bond_row(pos, res, portfolio, price_dt)
                for pos, res in zip(pos_dicts, bond_results)
                if res.get("error") is None
            ]
            if ch_bond_rows:
                await ch_execute(
                    "INSERT INTO quant.bond_price_history"
                    " (price_date, bond_id, position_id, portfolio_name,"
                    "  bond_type, bond_label, pricing_mode, curve_snapshot_id,"
                    "  face_amount, quantity, flat_rate,"
                    "  purchase_clean_price, purchase_real_clean_price,"
                    "  current_cpi, flat_inflation_rate,"
                    "  npv, clean_price, dirty_price, accrued_interest,"
                    "  ytm, modified_duration, convexity,"
                    "  index_ratio, inflation_adjusted_principal,"
                    "  real_clean_price, real_dirty_price, real_ytm,"
                    "  projected_final_notional) VALUES",
                    ch_bond_rows,
                )

            # 2. Portfolio summary → portfolio_risk_history
            tips_count = sum(1 for r in valid if r["bond_type"] == "tips")
            await ch_execute(
                "INSERT INTO quant.portfolio_risk_history"
                " (metric_date, portfolio_name, curve_snapshot_id,"
                "  bond_count, tips_count,"
                "  total_face_amount, total_npv, total_dv01,"
                "  wavg_modified_duration, wavg_convexity, wavg_ytm) VALUES",
                [{
                    "metric_date":            price_dt,
                    "portfolio_name":         portfolio,
                    "curve_snapshot_id":      None,
                    "bond_count":             len(valid),
                    "tips_count":             tips_count,
                    "total_face_amount":      round(sum(r["quantity"] for r in valid), 2),
                    "total_npv":              round(total_npv,   2),
                    "total_dv01":             round(total_dv01,  2),
                    "wavg_modified_duration": round(wavg_dur,    4),
                    "wavg_convexity":         round(wavg_convex, 4),
                    "wavg_ytm":               round(wavg_ytm,    6),
                }],
            )
            ch_saved = True
            logger.info(
                "reprice: saved %d bonds + portfolio snapshot to ClickHouse "
                "(portfolio=%s, date=%s)",
                len(ch_bond_rows), portfolio, today_str,
            )

        except Exception as exc:
            # CH being down must not abort the pricing response
            ch_error = str(exc)
            logger.warning("reprice: ClickHouse write failed — %s", exc)

    return {
        "price_date":     today_str,
        "portfolio_name": portfolio,
        "ch_saved":       ch_saved,
        "ch_error":       ch_error,
        "bonds":          bond_results,
        "portfolio": {
            "bond_count":             len(valid),
            "error_count":            len(bond_results) - len(valid),
            "total_face_value":       round(sum(r["quantity"] for r in valid), 2),
            "total_npv":              round(total_npv,   2),
            "total_dv01":             round(total_dv01,  2),
            "wavg_modified_duration": round(wavg_dur,    4),
            "wavg_convexity":         round(wavg_convex, 4),
            "wavg_ytm":               round(wavg_ytm,    6),
        },
    }

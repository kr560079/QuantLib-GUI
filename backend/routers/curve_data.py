"""
Curve Library endpoints — persist curve definitions, quotes, and snapshots.

POST   /api/curve-library                          — Create a curve definition
GET    /api/curve-library                          — List all active curves
DELETE /api/curve-library/{curve_id}               — Soft-delete a curve
GET    /api/curve-library/{curve_id}/quotes        — List quotes for a curve
POST   /api/curve-library/{curve_id}/quotes        — Add quotes (replaces existing)
POST   /api/curve-library/{curve_id}/upload-quotes — Bulk upload quotes from CSV
GET    /api/curve-library/quotes/csv-template      — Download blank quote CSV
POST   /api/curve-library/{curve_id}/snapshot      — Save a built curve result
GET    /api/curve-library/{curve_id}/snapshots     — List snapshots for a curve
GET    /api/curve-library/{curve_id}/latest        — Latest snapshot with all points
"""

from __future__ import annotations
import csv
import io
import json
import logging
from datetime import date, datetime
from typing import Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from db.postgres import get_conn

router = APIRouter()
logger = logging.getLogger(__name__)


# ─── Models ──────────────────────────────────────────────────────────────────

class CurveDefinitionRequest(BaseModel):
    curve_name: str
    curve_type: str = Field(..., pattern="^(bootstrap|fit)$")
    description: Optional[str] = None


class QuoteItem(BaseModel):
    instrument_type: str = Field(..., pattern="^(deposit|swap|bond)$")
    quote_date: Optional[str] = None      # defaults to today
    term: Optional[str] = None            # deposit / swap
    rate: Optional[float] = None          # deposit / swap
    maturity_date: Optional[str] = None   # bond
    coupon_rate: Optional[float] = None   # bond
    price: Optional[float] = None         # bond
    frequency: Optional[str] = None       # bond


class SetQuotesRequest(BaseModel):
    quotes: list[QuoteItem]
    replace_all: bool = True   # if True, deactivate old quotes first


class SaveSnapshotRequest(BaseModel):
    """Body sent after building a curve in the UI."""
    reference_date: str
    curve_type: str                        # e.g. "Bootstrap/LogLinear"
    interpolation: Optional[str] = None
    fit_method: Optional[str] = None
    fit_parameters: Optional[dict] = None  # {c0: …, c1: …}
    fit_iterations: Optional[int] = None
    points: list[dict]                     # CurvePoint list from the API response


# ─── Helpers ─────────────────────────────────────────────────────────────────

QUOTE_CSV_COLUMNS = [
    "instrument_type", "term", "rate",
    "maturity_date", "coupon_rate", "price", "frequency", "quote_date",
]


_DATE_FORMATS = ('%Y-%m-%d', '%m/%d/%Y', '%m/%d/%y', '%d/%m/%Y', '%d-%m-%Y', '%Y%m%d')

def _parse_date(v) -> date | None:
    """Accept ISO, M/D/YYYY, D/M/YYYY — return a Python date object (asyncpg needs it, not a string)."""
    if not v or not str(v).strip():
        return None
    v = str(v).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Cannot parse date '{v}' — use YYYY-MM-DD or MM/DD/YYYY")


def _parse_quote_row(row: dict) -> dict:
    def _float(v): return float(v) if v not in (None, "") and str(v).strip() != "" else None
    def _str(v):   return str(v).strip() or None
    return {
        "instrument_type": row.get("instrument_type", "").strip(),
        "quote_date":      _parse_date(row.get("quote_date")) or date.today(),
        "term":            _str(row.get("term")),
        "rate":            _float(row.get("rate")),
        "maturity_date":   _parse_date(row.get("maturity_date")),   # None for deposits/swaps
        "coupon_rate":     _float(row.get("coupon_rate")),
        "price":           _float(row.get("price")),
        "frequency":       _str(row.get("frequency")),
    }


# ─── Endpoints ───────────────────────────────────────────────────────────────

# ── Curve definitions ─────────────────────────────────────────────────────────

@router.post("", summary="Create a curve definition")
async def create_curve(
    req: CurveDefinitionRequest,
    conn: asyncpg.Connection = Depends(get_conn),
):
    try:
        row = await conn.fetchrow(
            "INSERT INTO quant.curve_definitions(curve_name, curve_type, description) "
            "VALUES ($1, $2, $3) RETURNING curve_id, curve_name, curve_type, created_at",
            req.curve_name, req.curve_type, req.description,
        )
        return dict(row)
    except asyncpg.UniqueViolationError:
        raise HTTPException(status_code=409, detail=f"Curve '{req.curve_name}' already exists")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("", summary="List active curve definitions")
async def list_curves(conn: asyncpg.Connection = Depends(get_conn)):
    try:
        rows = await conn.fetch(
            """
            SELECT
                d.curve_id, d.curve_name, d.curve_type, d.description,
                d.created_at, d.updated_at,
                s.snapshot_id, s.reference_date AS last_built,
                s.snapshot_type AS last_curve_type
            FROM quant.curve_definitions d
            LEFT JOIN quant.v_curve_latest_snapshot s USING (curve_id)
            WHERE d.is_active
            ORDER BY d.curve_name
            """
        )
        return [dict(r) for r in rows]
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.delete("/{curve_id}", summary="Soft-delete a curve definition")
async def delete_curve(
    curve_id: int,
    conn: asyncpg.Connection = Depends(get_conn),
):
    try:
        result = await conn.execute(
            "UPDATE quant.curve_definitions SET is_active = FALSE WHERE curve_id = $1 AND is_active",
            curve_id,
        )
        if result == "UPDATE 0":
            raise HTTPException(status_code=404, detail="Curve not found")
        return {"deleted": curve_id}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ── Curve quotes ──────────────────────────────────────────────────────────────

@router.get("/{curve_id}/quotes", summary="List quotes for a curve")
async def get_quotes(
    curve_id: int,
    conn: asyncpg.Connection = Depends(get_conn),
):
    try:
        rows = await conn.fetch(
            "SELECT * FROM quant.curve_quotes "
            "WHERE curve_id = $1 AND is_active "
            "ORDER BY instrument_type, term, maturity_date",
            curve_id,
        )
        return [dict(r) for r in rows]
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/{curve_id}/quotes", summary="Set quotes for a curve")
async def set_quotes(
    curve_id: int,
    req: SetQuotesRequest,
    conn: asyncpg.Connection = Depends(get_conn),
):
    """
    Replace (default) or append quotes for a curve.
    With replace_all=True, deactivates existing quotes first.
    """
    try:
        async with conn.transaction():
            if req.replace_all:
                await conn.execute(
                    "UPDATE quant.curve_quotes SET is_active = FALSE WHERE curve_id = $1",
                    curve_id,
                )
            inserted = 0
            for q in req.quotes:
                await conn.execute(
                    """
                    INSERT INTO quant.curve_quotes(
                        curve_id, instrument_type, quote_date,
                        term, rate,
                        maturity_date, coupon_rate, price, frequency
                    ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
                    """,
                    curve_id,
                    q.instrument_type,
                    q.quote_date or date.today().isoformat(),
                    q.term, q.rate,
                    q.maturity_date, q.coupon_rate, q.price, q.frequency,
                )
                inserted += 1
        return {"curve_id": curve_id, "inserted": inserted}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/quotes/csv-template", summary="Download blank quote CSV template")
async def quote_csv_template():
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=QUOTE_CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    # Deposit example
    writer.writerow({"instrument_type": "deposit", "term": "3M", "rate": "0.0315",
                     "maturity_date": "", "coupon_rate": "", "price": "", "frequency": "",
                     "quote_date": date.today().isoformat()})
    # Swap example
    writer.writerow({"instrument_type": "swap", "term": "2Y", "rate": "0.0350",
                     "maturity_date": "", "coupon_rate": "", "price": "", "frequency": "",
                     "quote_date": date.today().isoformat()})
    # Bond example (for fit curves)
    writer.writerow({"instrument_type": "bond", "term": "", "rate": "",
                     "maturity_date": "2034-01-15", "coupon_rate": "0.040",
                     "price": "100.0", "frequency": "Semiannual",
                     "quote_date": date.today().isoformat()})
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=curve_quotes_template.csv"},
    )


@router.post("/{curve_id}/upload-quotes", summary="Upload quotes from CSV/TSV")
async def upload_quotes(
    curve_id: int,
    file: UploadFile = File(...),
    conn: asyncpg.Connection = Depends(get_conn),
):
    """
    Accepts comma-separated (.csv) or tab-separated (.csv/.txt/.tsv) files.
    Date columns accept YYYY-MM-DD, M/D/YYYY, or MM/DD/YYYY.
    Columns for the non-applicable instrument type (e.g. maturity_date for swaps)
    can be left blank.
    """
    content = await file.read()
    try:
        text = content.decode("utf-8-sig")   # strips Excel BOM
    except UnicodeDecodeError:
        text = content.decode("latin-1")

    # Auto-detect delimiter: tab, comma, pipe, semicolon
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=',\t|;')
    except csv.Error:
        dialect = csv.excel   # fall back to comma

    reader = csv.DictReader(io.StringIO(text), dialect=dialect)

    # Parse rows — collect errors per row instead of aborting immediately
    rows, parse_errors = [], []
    for i, raw in enumerate(reader, start=2):   # start=2: row 1 is header
        try:
            rows.append(_parse_quote_row(raw))
        except ValueError as exc:
            parse_errors.append(f"Row {i}: {exc}")

    if not rows and not parse_errors:
        raise HTTPException(status_code=400, detail="File is empty or has no data rows")
    if parse_errors and not rows:
        raise HTTPException(status_code=422, detail="; ".join(parse_errors))

    try:
        async with conn.transaction():
            await conn.execute(
                "UPDATE quant.curve_quotes SET is_active = FALSE WHERE curve_id = $1",
                curve_id,
            )
            await conn.executemany(
                """
                INSERT INTO quant.curve_quotes(
                    curve_id, instrument_type, quote_date,
                    term, rate, maturity_date, coupon_rate, price, frequency
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
                """,
                [
                    (
                        curve_id,
                        r["instrument_type"],
                        r["quote_date"],      # Python date object — asyncpg handles it
                        r["term"], r["rate"],
                        r["maturity_date"], r["coupon_rate"], r["price"], r["frequency"],
                    )
                    for r in rows
                ],
            )
        result = {"curve_id": curve_id, "inserted": len(rows)}
        if parse_errors:
            result["warnings"] = parse_errors   # partial success
        return result
    except Exception as exc:
        logger.error("upload_quotes failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ── Curve snapshots ───────────────────────────────────────────────────────────

@router.post("/{curve_id}/snapshot", summary="Save a built curve snapshot")
async def save_snapshot(
    curve_id: int,
    req: SaveSnapshotRequest,
    conn: asyncpg.Connection = Depends(get_conn),
):
    """
    Called by the UI after successfully building a curve.
    Persists the curve output (all sampled points) to PostgreSQL.
    """
    try:
        snapshot_id = await conn.fetchval(
            "SELECT quant.fn_save_curve_snapshot($1,$2,$3,$4,$5,$6,$7,$8)",
            curve_id,
            req.reference_date,
            req.curve_type,
            req.interpolation,
            req.fit_method,
            json.dumps(req.fit_parameters) if req.fit_parameters else None,
            req.fit_iterations,
            json.dumps(req.points),
        )
        return {"curve_id": curve_id, "snapshot_id": snapshot_id}
    except Exception as exc:
        logger.error("save_snapshot failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/{curve_id}/snapshots", summary="List snapshots for a curve")
async def list_snapshots(
    curve_id: int,
    conn: asyncpg.Connection = Depends(get_conn),
):
    try:
        rows = await conn.fetch(
            "SELECT snapshot_id, reference_date, curve_type, interpolation, "
            "       fit_method, fit_iterations, created_at "
            "FROM quant.curve_snapshots WHERE curve_id = $1 "
            "ORDER BY created_at DESC",
            curve_id,
        )
        return [dict(r) for r in rows]
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/{curve_id}/latest", summary="Latest snapshot with curve points")
async def latest_snapshot(
    curve_id: int,
    conn: asyncpg.Connection = Depends(get_conn),
):
    """Return the most recent snapshot metadata plus all sampled curve points."""
    try:
        snap = await conn.fetchrow(
            "SELECT * FROM quant.v_curve_latest_snapshot WHERE curve_id = $1",
            curve_id,
        )
        if snap is None:
            raise HTTPException(status_code=404, detail="No snapshots found for this curve")

        points = await conn.fetch(
            "SELECT tenor, target_date, years, zero_rate, discount_factor, forward_rate "
            "FROM quant.curve_snapshot_points WHERE snapshot_id = $1 "
            "ORDER BY years",
            snap["snapshot_id"],
        )
        return {
            **dict(snap),
            "points": [dict(p) for p in points],
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

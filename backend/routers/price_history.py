"""
Price-history endpoints — ClickHouse time-series store.

POST /api/price-history          — Save one pricing result (bond or portfolio)
GET  /api/price-history          — Query pricing history
POST /api/price-history/risk     — Save a portfolio-level risk snapshot
GET  /api/price-history/risk     — Query portfolio risk history
"""

from __future__ import annotations
import logging
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from db.clickhouse import ch_execute, ch_query

router = APIRouter()
logger = logging.getLogger(__name__)


# ─── Models ──────────────────────────────────────────────────────────────────

class BondPriceRecord(BaseModel):
    """One row in quant.bond_price_history."""
    price_date: str                      # ISO date
    bond_id: int
    bond_type: str
    bond_label: str = ""
    portfolio_name: str = "default"
    position_id: Optional[int] = None
    pricing_mode: str = "rate"
    curve_snapshot_id: Optional[int] = None

    face_amount: float = 100.0
    quantity: Optional[float] = None
    flat_rate: Optional[float] = None
    purchase_clean_price: Optional[float] = None
    purchase_real_clean_price: Optional[float] = None
    current_cpi: Optional[float] = None
    flat_inflation_rate: Optional[float] = None

    # Standard outputs
    npv: float
    clean_price: float
    dirty_price: float
    accrued_interest: float
    ytm: Optional[float] = None
    modified_duration: Optional[float] = None
    convexity: Optional[float] = None

    # TIPS
    index_ratio: Optional[float] = None
    inflation_adjusted_principal: Optional[float] = None
    real_clean_price: Optional[float] = None
    real_dirty_price: Optional[float] = None
    real_ytm: Optional[float] = None
    projected_final_notional: Optional[float] = None


class PortfolioRiskRecord(BaseModel):
    """One row in quant.portfolio_risk_history."""
    metric_date: str
    portfolio_name: str
    curve_snapshot_id: Optional[int] = None
    bond_count: int
    tips_count: int = 0
    total_face_amount: float
    total_npv: float
    total_dv01: Optional[float] = None
    wavg_modified_duration: Optional[float] = None
    wavg_convexity: Optional[float] = None
    wavg_ytm: Optional[float] = None


# ─── Endpoints ───────────────────────────────────────────────────────────────

@router.post("", summary="Save a bond pricing result to ClickHouse")
async def save_price(record: BondPriceRecord):
    row = record.model_dump()
    row["price_date"] = date.fromisoformat(row["price_date"])   # clickhouse-driver wants date obj
    try:
        await ch_execute(
            "INSERT INTO quant.bond_price_history VALUES",
            [row],
        )
        return {"saved": True}
    except Exception as exc:
        logger.error("save_price failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("", summary="Query bond price history from ClickHouse")
async def get_price_history(
    bond_id: Optional[int] = Query(None),
    portfolio: Optional[str] = Query(None),
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str]   = Query(None, alias="to"),
    limit: int = Query(500, le=5000),
):
    conditions = []
    params: dict = {}
    if bond_id:
        conditions.append("bond_id = %(bond_id)s")
        params["bond_id"] = bond_id
    if portfolio:
        conditions.append("portfolio_name = %(portfolio)s")
        params["portfolio"] = portfolio
    if from_date:
        conditions.append("price_date >= %(from_date)s")
        params["from_date"] = date.fromisoformat(from_date)
    if to_date:
        conditions.append("price_date <= %(to_date)s")
        params["to_date"] = date.fromisoformat(to_date)

    where = "WHERE " + " AND ".join(conditions) if conditions else ""
    query = (
        f"SELECT * FROM quant.bond_price_history {where} "
        f"ORDER BY price_date DESC, priced_at DESC "
        f"LIMIT %(limit)s"
    )
    params["limit"] = limit
    try:
        return await ch_query(query, params)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/risk", summary="Save a portfolio risk snapshot to ClickHouse")
async def save_risk(record: PortfolioRiskRecord):
    row = record.model_dump()
    row["metric_date"] = date.fromisoformat(row["metric_date"])
    try:
        await ch_execute(
            "INSERT INTO quant.portfolio_risk_history VALUES",
            [row],
        )
        return {"saved": True}
    except Exception as exc:
        logger.error("save_risk failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/risk", summary="Query portfolio risk history from ClickHouse")
async def get_risk_history(
    portfolio: Optional[str] = Query(None),
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str]   = Query(None, alias="to"),
    limit: int = Query(200, le=2000),
):
    conditions = []
    params: dict = {}
    if portfolio:
        conditions.append("portfolio_name = %(portfolio)s")
        params["portfolio"] = portfolio
    if from_date:
        conditions.append("metric_date >= %(from_date)s")
        params["from_date"] = date.fromisoformat(from_date)
    if to_date:
        conditions.append("metric_date <= %(to_date)s")
        params["to_date"] = date.fromisoformat(to_date)

    where = "WHERE " + " AND ".join(conditions) if conditions else ""
    query = (
        f"SELECT * FROM quant.portfolio_risk_history {where} "
        f"ORDER BY metric_date DESC, calculated_at DESC "
        f"LIMIT %(limit)s"
    )
    params["limit"] = limit
    try:
        return await ch_query(query, params)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

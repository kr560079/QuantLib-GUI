"""
Bond pricing endpoints.

POST /api/bonds/price          — Fixed-rate bond
POST /api/bonds/zero/price     — Zero-coupon bond
POST /api/bonds/tips/price     — TIPS / CPI-linked bond

Each endpoint supports two pricing modes controlled by optional fields:
  • Rate-based mode   (default): provide flat_rate / real_discount_rate
  • Secondary market  mode:      provide purchase_clean_price + purchase_date
"""

from __future__ import annotations
from datetime import date as pydate
from typing import Optional, List
import QuantLib as ql
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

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


def _ql_date(s: str) -> ql.Date:
    d = pydate.fromisoformat(s)
    return ql.Date(d.day, d.month, d.year)


def _str_date(d: ql.Date) -> str:
    return f"{d.year():04d}-{d.month():02d}-{d.dayOfMonth():02d}"


def _flat_curve(rate: float, ref: ql.Date, dc: ql.DayCounter) -> ql.YieldTermStructureHandle:
    return ql.YieldTermStructureHandle(
        ql.FlatForward(ref, ql.QuoteHandle(ql.SimpleQuote(rate)), dc)
    )


# ---------------------------------------------------------------------------
# Shared Response Models
# ---------------------------------------------------------------------------

class CashflowItem(BaseModel):
    date: str
    amount: float


class BondPriceResponse(BaseModel):
    npv: float
    clean_price: float
    dirty_price: float
    accrued_interest: float
    ytm: float
    modified_duration: float
    convexity: float
    cashflows: List[CashflowItem]


# ---------------------------------------------------------------------------
# Fixed-Rate Bond
# ---------------------------------------------------------------------------

class FixedRateBondRequest(BaseModel):
    today: str = Field(..., example="2024-01-15")
    settlement_days: int = Field(2, ge=0, le=10)
    issue_date: str = Field(..., example="2022-01-15")
    maturity: str = Field(..., example="2029-01-15")
    coupon_rate: float = Field(..., gt=0, lt=1, example=0.045)
    face_amount: float = Field(100.0, gt=0)
    redemption: float = Field(100.0, gt=0)
    frequency: str = Field("Semiannual")
    day_count: str = Field("ActualActual")
    business_day_convention: str = Field("ModifiedFollowing")
    # Rate-based mode
    flat_rate: Optional[float] = Field(None, example=0.04,
        description="Flat discount rate (rate mode). Defaults to coupon_rate if omitted.")
    # Secondary market mode — both required together; presence triggers secondary mode
    purchase_date: Optional[str] = Field(None, example="2024-01-17",
        description="Settlement date of the secondary-market purchase (YYYY-MM-DD)")
    purchase_clean_price: Optional[float] = Field(None, example=95.5, gt=0,
        description="Market clean price (% of par). Triggers secondary-market mode.")


@router.post("/price", response_model=BondPriceResponse, summary="Price a fixed-rate bond")
def price_fixed_bond(req: FixedRateBondRequest):
    try:
        dc = _DAY_COUNTS.get(req.day_count)
        if dc is None:
            raise HTTPException(400, f"Unknown day_count '{req.day_count}'. Valid: {list(_DAY_COUNTS)}")
        freq = _FREQUENCIES.get(req.frequency)
        if freq is None:
            raise HTTPException(400, f"Unknown frequency '{req.frequency}'. Valid: {list(_FREQUENCIES)}")
        conv = _CONVENTIONS.get(req.business_day_convention, ql.ModifiedFollowing)

        today    = _ql_date(req.today)
        issue    = _ql_date(req.issue_date)
        maturity = _ql_date(req.maturity)

        # Build bond (invariant across modes)
        calendar = ql.TARGET()
        schedule = ql.Schedule(
            issue, maturity, ql.Period(freq), calendar,
            conv, conv, ql.DateGeneration.Backward, False,
        )
        bond = ql.FixedRateBond(
            req.settlement_days, req.face_amount, schedule,
            [req.coupon_rate], dc, conv, req.redemption, issue,
        )

        if req.purchase_clean_price is not None:
            # ── Secondary market mode ──────────────────────────────────────
            settle = _ql_date(req.purchase_date) if req.purchase_date else today
            ql.Settings.instance().evaluationDate = settle

            # Implied YTM from market clean price at settlement date
            # pip 1.42.x: price must be wrapped in BondPrice, not passed as a plain float
            bp  = ql.BondPrice(req.purchase_clean_price, ql.BondPrice.Clean)
            ytm = bond.bondYield(bp, dc, ql.Compounded, freq, settle)

            # Set engine for NPV consistency
            bond.setPricingEngine(ql.DiscountingBondEngine(_flat_curve(ytm, settle, dc)))

            clean   = req.purchase_clean_price
            accrued = bond.accruedAmount(settle)
            dirty   = clean + accrued
            npv     = dirty * req.face_amount / 100

        else:
            # ── Rate-based mode (original behaviour) ──────────────────────
            ql.Settings.instance().evaluationDate = today
            discount_rate = req.flat_rate if req.flat_rate is not None else req.coupon_rate
            bond.setPricingEngine(ql.DiscountingBondEngine(_flat_curve(discount_rate, today, dc)))

            npv     = bond.NPV()
            clean   = bond.cleanPrice()
            dirty   = bond.dirtyPrice()
            accrued = bond.accruedAmount()
            ytm     = bond.bondYield(dc, ql.Compounded, freq)

        mod_dur  = ql.BondFunctions.duration(bond, ytm, dc, ql.Compounded, freq, ql.Duration.Modified)
        conv_val = ql.BondFunctions.convexity(bond, ytm, dc, ql.Compounded, freq)
        cashflows = [
            CashflowItem(date=_str_date(cf.date()), amount=round(cf.amount(), 6))
            for cf in bond.cashflows() if cf.amount() != 0
        ]

        return BondPriceResponse(
            npv=round(npv, 6), clean_price=round(clean, 6), dirty_price=round(dirty, 6),
            accrued_interest=round(accrued, 6), ytm=round(ytm, 8),
            modified_duration=round(mod_dur, 6), convexity=round(conv_val, 6),
            cashflows=cashflows,
        )

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Zero-Coupon Bond
# ---------------------------------------------------------------------------

class ZeroCouponBondRequest(BaseModel):
    today: str = Field(..., example="2024-01-15")
    settlement_days: int = Field(2, ge=0, le=10)
    maturity: str = Field(..., example="2029-01-15")
    issue_date: str = Field(..., example="2022-01-15")
    face_amount: float = Field(100.0, gt=0)
    redemption: float = Field(100.0, gt=0)
    # Rate-based mode
    flat_rate: Optional[float] = Field(None, example=0.04)
    # Secondary market mode
    purchase_date: Optional[str] = Field(None, example="2024-01-17")
    purchase_clean_price: Optional[float] = Field(None, example=80.0, gt=0,
        description="Market price (% of par). For zero-coupons clean = dirty.")


@router.post("/zero/price", response_model=BondPriceResponse, summary="Price a zero-coupon bond")
def price_zero_bond(req: ZeroCouponBondRequest):
    try:
        today    = _ql_date(req.today)
        maturity = _ql_date(req.maturity)
        issue    = _ql_date(req.issue_date)
        dc       = ql.Actual365Fixed()

        bond = ql.ZeroCouponBond(
            req.settlement_days, ql.TARGET(), req.face_amount,
            maturity, ql.Following, req.redemption, issue,
        )

        if req.purchase_clean_price is not None:
            # ── Secondary market mode ──────────────────────────────────────
            settle = _ql_date(req.purchase_date) if req.purchase_date else today
            ql.Settings.instance().evaluationDate = settle

            bp  = ql.BondPrice(req.purchase_clean_price, ql.BondPrice.Clean)
            ytm = bond.bondYield(bp, dc, ql.Compounded, ql.Annual, settle)
            bond.setPricingEngine(ql.DiscountingBondEngine(_flat_curve(ytm, settle, dc)))

            clean   = req.purchase_clean_price
            accrued = bond.accruedAmount(settle)
            dirty   = clean + accrued
            npv     = dirty * req.face_amount / 100

        else:
            # ── Rate-based mode ────────────────────────────────────────────
            ql.Settings.instance().evaluationDate = today
            discount_rate = req.flat_rate if req.flat_rate is not None else 0.04
            bond.setPricingEngine(ql.DiscountingBondEngine(_flat_curve(discount_rate, today, dc)))

            npv     = bond.NPV()
            clean   = bond.cleanPrice()
            dirty   = bond.dirtyPrice()
            accrued = bond.accruedAmount()
            ytm     = bond.bondYield(dc, ql.Compounded, ql.Annual)

        mod_dur  = ql.BondFunctions.duration(bond, ytm, dc, ql.Compounded, ql.Annual, ql.Duration.Modified)
        conv_val = ql.BondFunctions.convexity(bond, ytm, dc, ql.Compounded, ql.Annual)
        cashflows = [
            CashflowItem(date=_str_date(cf.date()), amount=round(cf.amount(), 6))
            for cf in bond.cashflows() if cf.amount() != 0
        ]

        return BondPriceResponse(
            npv=round(npv, 6), clean_price=round(clean, 6), dirty_price=round(dirty, 6),
            accrued_interest=round(accrued, 6), ytm=round(ytm, 8),
            modified_duration=round(mod_dur, 6), convexity=round(conv_val, 6),
            cashflows=cashflows,
        )

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# TIPS (Treasury Inflation-Protected Securities / CPI-linked bond)
# ---------------------------------------------------------------------------

class TIPSBondRequest(BaseModel):
    today: str = Field(..., example="2024-01-15")
    settlement_days: int = Field(1, ge=0, le=5, description="US TIPS settle T+1")
    issue_date: str = Field(..., example="2022-01-15")
    maturity: str = Field(..., example="2032-01-15")
    real_coupon_rate: float = Field(..., gt=0, lt=0.2, example=0.00625)
    face_amount: float = Field(1000.0, gt=0)
    base_cpi: float = Field(..., gt=0, example=280.0,
                            description="CPI at the issue / reference date")
    current_cpi: float = Field(..., gt=0, example=315.0,
                               description="Latest observed CPI level")
    flat_inflation_rate: float = Field(0.025, gt=-0.1, lt=0.5,
                                       description="Assumed annual inflation going forward")
    observation_lag_months: int = Field(3, ge=1, le=6)
    # Rate-based mode
    real_discount_rate: Optional[float] = Field(None, example=0.00625,
        description="Real discount rate (rate mode). Defaults to real coupon rate if omitted.")
    # Secondary market mode
    purchase_date: Optional[str] = Field(None, example="2024-01-16",
        description="Settlement date of the secondary-market purchase (YYYY-MM-DD)")
    purchase_real_clean_price: Optional[float] = Field(None, example=93.26, gt=0,
        description="Real clean price from confirm (% of par). Triggers secondary-market mode.")
    purchase_inflation_factor: Optional[float] = Field(None, example=1.125, gt=0,
        description="CPI factor from trade confirm. Approximated from CPI data if omitted.")


class TIPSBondResponse(BaseModel):
    npv: float
    clean_price: float           # nominal clean price (% of par)
    dirty_price: float
    accrued_interest: float
    modified_duration: float
    convexity: float
    cashflows: List[CashflowItem]
    index_ratio: float
    inflation_adjusted_principal: float
    real_clean_price: float
    real_dirty_price: float
    real_ytm: float
    projected_final_notional: float


def _add_cpi_fixings(
    cpi_index: ql.ZeroInflationIndex,
    issue_date: ql.Date,
    reference_date: ql.Date,       # upper bound for fixings (today OR purchase_date)
    obs_lag_months: int,
    base_cpi: float,
    current_cpi: float,
    flat_inflation_rate: float,
) -> None:
    """
    Add monthly CPI fixings on the 1st of each month from
    (issue_date − obs_lag) to (reference_date − obs_lag + 1 month) inclusive.
    The +1 month ensures CPI.Linear interpolation can bracket the observation date.
    The final month is overridden with current_cpi.
    """
    fix_dc = ql.Actual365Fixed()

    # Anchor: 1st of month obs_lag_months before issue_date
    s_m, s_y = issue_date.month() - obs_lag_months, issue_date.year()
    while s_m <= 0:
        s_m += 12; s_y -= 1
    anchor = ql.Date(1, s_m, s_y)

    # End: 1st of month (obs_lag_months − 1) before reference_date
    # (+1 month so Linear interpolation can bracket the observation date)
    e_m, e_y = reference_date.month() - obs_lag_months + 1, reference_date.year()
    while e_m <= 0:
        e_m += 12; e_y -= 1
    end_fix = ql.Date(1, e_m, e_y)

    y, m = anchor.year(), anchor.month()
    while True:
        d = ql.Date(1, m, y)
        if d > end_fix:
            break
        years   = fix_dc.yearFraction(anchor, d)
        cpi_val = base_cpi * ((1 + flat_inflation_rate) ** years)
        cpi_index.addFixing(d, cpi_val, True)
        m += 1
        if m > 12:
            m, y = 1, y + 1

    # Override the final month with the actual observed CPI
    cpi_index.addFixing(end_fix, current_cpi, True)


def _build_zic(ref_date: ql.Date, obs_lag_months: int,
               flat_inflation_rate: float) -> ql.ZeroInflationCurve:
    """Build a flat ZeroInflationCurve anchored at ref_date."""
    b_m, b_y = ref_date.month() - obs_lag_months, ref_date.year()
    while b_m <= 0:
        b_m += 12; b_y -= 1
    base_date = ql.Date(1, b_m, b_y)
    end_date  = ref_date + ql.Period(50, ql.Years)
    zic = ql.ZeroInflationCurve(
        ref_date, [base_date, end_date],
        [flat_inflation_rate, flat_inflation_rate],
        ql.Monthly, ql.Actual365Fixed(),
    )
    zic.enableExtrapolation()
    return zic


@router.post("/tips/price", response_model=TIPSBondResponse,
             summary="Price a TIPS (CPI-linked) bond")
def price_tips_bond(req: TIPSBondRequest):
    try:
        today    = _ql_date(req.today)
        issue    = _ql_date(req.issue_date)
        maturity = _ql_date(req.maturity)
        dc       = ql.ActualActual(ql.ActualActual.Bond)
        obs_lag  = ql.Period(req.observation_lag_months, ql.Months)
        calendar = ql.UnitedStates(ql.UnitedStates.GovernmentBond)

        if maturity <= today:
            raise HTTPException(400, "Maturity must be after evaluation date.")
        if issue >= maturity:
            raise HTTPException(400, "Issue date must be before maturity.")

        # Determine pricing mode and reference date for fixings / evaluation
        secondary = req.purchase_real_clean_price is not None
        settle    = _ql_date(req.purchase_date) if (secondary and req.purchase_date) else today
        eval_date = settle if secondary else today

        ql.Settings.instance().evaluationDate = eval_date

        # ── ZeroInflationCurve (flat) ─────────────────────────────────────
        zic = _build_zic(eval_date, req.observation_lag_months, req.flat_inflation_rate)

        # ── USCPI index + fixings ─────────────────────────────────────────
        ql.IndexManager.instance().clearHistories()
        cpi_index = ql.USCPI(ql.ZeroInflationTermStructureHandle(zic))
        _add_cpi_fixings(
            cpi_index, issue,
            reference_date=eval_date,       # fixings up to purchase date in secondary mode
            obs_lag_months=req.observation_lag_months,
            base_cpi=req.base_cpi,
            current_cpi=req.current_cpi,
            flat_inflation_rate=req.flat_inflation_rate,
        )

        # ── Semiannual schedule ───────────────────────────────────────────
        schedule = ql.Schedule(
            issue, maturity, ql.Period(ql.Semiannual), calendar,
            ql.Unadjusted, ql.Unadjusted, ql.DateGeneration.Backward, False,
        )

        # ── CPIBond — pip 1.42.x: growthOnly is 3rd bool arg ─────────────
        bond = ql.CPIBond(
            req.settlement_days, req.face_amount,
            False,                      # growthOnly = False → standard TIPS
            req.base_cpi, obs_lag, cpi_index, ql.CPI.Linear,
            schedule, [req.real_coupon_rate], dc,
            ql.ModifiedFollowing, issue,
        )

        if secondary:
            # ── Secondary market mode ─────────────────────────────────────
            # Factor: use confirm value if provided, else approximate from CPI
            factor = req.purchase_inflation_factor \
                     if req.purchase_inflation_factor is not None \
                     else req.current_cpi / req.base_cpi

            nominal_clean = req.purchase_real_clean_price * factor

            # Implied nominal YTM from the purchase nominal clean price
            bp          = ql.BondPrice(nominal_clean, ql.BondPrice.Clean)
            nominal_ytm = bond.bondYield(bp, dc, ql.Compounded, ql.Semiannual, settle)
            real_ytm    = (1 + nominal_ytm) / (1 + req.flat_inflation_rate) - 1

            bond.setPricingEngine(ql.DiscountingBondEngine(_flat_curve(nominal_ytm, settle, dc)))

            index_ratio   = factor
            accrued       = bond.accruedAmount(settle)
            nominal_dirty = nominal_clean + accrued
            npv           = nominal_dirty * req.face_amount / 100

        else:
            # ── Rate-based mode ───────────────────────────────────────────
            real_rate    = req.real_discount_rate \
                           if req.real_discount_rate is not None else req.real_coupon_rate
            nominal_rate = real_rate + req.flat_inflation_rate
            bond.setPricingEngine(ql.DiscountingBondEngine(_flat_curve(nominal_rate, today, dc)))

            index_ratio   = req.current_cpi / req.base_cpi
            nominal_clean = bond.cleanPrice()
            nominal_dirty = bond.dirtyPrice()
            npv           = bond.NPV()
            accrued       = bond.accruedAmount()
            nominal_ytm   = bond.bondYield(dc, ql.Compounded, ql.Semiannual)
            real_ytm      = (1 + nominal_ytm) / (1 + req.flat_inflation_rate) - 1

        # ── Analytics (shared) ────────────────────────────────────────────
        mod_dur  = ql.BondFunctions.duration(
            bond, nominal_ytm, dc, ql.Compounded, ql.Semiannual, ql.Duration.Modified
        )
        conv_val = ql.BondFunctions.convexity(
            bond, nominal_ytm, dc, ql.Compounded, ql.Semiannual
        )
        ref_for_projection = eval_date
        years_to_mat  = dc.yearFraction(ref_for_projection, maturity)
        proj_notional = req.face_amount * index_ratio * \
                        (1 + req.flat_inflation_rate) ** years_to_mat

        cashflows = [
            CashflowItem(date=_str_date(cf.date()), amount=round(cf.amount(), 6))
            for cf in bond.cashflows() if cf.amount() != 0
        ]

        return TIPSBondResponse(
            npv=round(npv, 6),
            clean_price=round(nominal_clean, 6),
            dirty_price=round(nominal_dirty, 6),
            accrued_interest=round(accrued, 6),
            modified_duration=round(mod_dur, 6),
            convexity=round(conv_val, 6),
            cashflows=cashflows,
            index_ratio=round(index_ratio, 6),
            inflation_adjusted_principal=round(req.face_amount * index_ratio, 4),
            real_clean_price=round(nominal_clean / index_ratio, 6),
            real_dirty_price=round(nominal_dirty / index_ratio, 6),
            real_ytm=round(real_ytm, 8),
            projected_final_notional=round(proj_notional, 4),
        )

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

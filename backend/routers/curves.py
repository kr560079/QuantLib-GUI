"""
Yield curve endpoints.

POST /api/curves/bootstrap  — Bootstrap from deposits + swaps
POST /api/curves/fit        — Fit parametric curve to bond portfolio
"""

from __future__ import annotations
from datetime import date as pydate
from typing import List, Dict, Any, Optional
import QuantLib as ql
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ql_date(s: str) -> ql.Date:
    d = pydate.fromisoformat(s)
    return ql.Date(d.day, d.month, d.year)


def _str_date(d: ql.Date) -> str:
    return f"{d.year():04d}-{d.month():02d}-{d.dayOfMonth():02d}"


_PERIOD_MAP = {
    "1D": ql.Period(1, ql.Days),
    "1W": ql.Period(1, ql.Weeks),
    "1M": ql.Period(1, ql.Months),
    "2M": ql.Period(2, ql.Months),
    "3M": ql.Period(3, ql.Months),
    "6M": ql.Period(6, ql.Months),
    "9M": ql.Period(9, ql.Months),
    "1Y": ql.Period(1, ql.Years),
    "2Y": ql.Period(2, ql.Years),
    "3Y": ql.Period(3, ql.Years),
    "4Y": ql.Period(4, ql.Years),
    "5Y": ql.Period(5, ql.Years),
    "7Y": ql.Period(7, ql.Years),
    "10Y": ql.Period(10, ql.Years),
    "12Y": ql.Period(12, ql.Years),
    "15Y": ql.Period(15, ql.Years),
    "20Y": ql.Period(20, ql.Years),
    "25Y": ql.Period(25, ql.Years),
    "30Y": ql.Period(30, ql.Years),
}

# Standard output tenors
_OUTPUT_TENORS = [
    ("3M",  ql.Period(3,  ql.Months)),
    ("6M",  ql.Period(6,  ql.Months)),
    ("1Y",  ql.Period(1,  ql.Years)),
    ("2Y",  ql.Period(2,  ql.Years)),
    ("3Y",  ql.Period(3,  ql.Years)),
    ("5Y",  ql.Period(5,  ql.Years)),
    ("7Y",  ql.Period(7,  ql.Years)),
    ("10Y", ql.Period(10, ql.Years)),
    ("15Y", ql.Period(15, ql.Years)),
    ("20Y", ql.Period(20, ql.Years)),
    ("30Y", ql.Period(30, ql.Years)),
]


def _sample_curve(yts: ql.YieldTermStructure, ref_date: ql.Date) -> List[Dict[str, Any]]:
    """Sample a yield curve at standard tenors."""
    dc = ql.Actual365Fixed()
    calendar = ql.TARGET()
    results = []
    for label, period in _OUTPUT_TENORS:
        try:
            target = calendar.advance(ref_date, period)
            if target <= ref_date:
                continue
            t = dc.yearFraction(ref_date, target)
            zero = yts.zeroRate(target, dc, ql.Compounded, ql.Annual).rate()
            df = yts.discount(target)
            # 3M forward rate starting at target
            fwd_end = calendar.advance(target, ql.Period(3, ql.Months))
            fwd = yts.forwardRate(target, fwd_end, dc, ql.Compounded, ql.Annual).rate()
            results.append({
                "tenor": label,
                "years": round(t, 4),
                "date": _str_date(target),
                "zero_rate": round(zero * 100, 6),       # in percent
                "discount_factor": round(df, 8),
                "forward_rate": round(fwd * 100, 6),     # in percent
            })
        except Exception:
            pass  # skip tenors beyond the curve
    return results


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------

class RatePoint(BaseModel):
    term: str = Field(..., example="6M")
    rate: float = Field(..., example=0.03385)


class BootstrapRequest(BaseModel):
    today: str = Field(..., example="2024-01-15")
    deposits: List[RatePoint] = Field(default_factory=list)
    swaps: List[RatePoint] = Field(default_factory=list)
    interpolation: str = Field("LogLinear", example="LogLinear")


class BondInput(BaseModel):
    maturity: str = Field(..., example="2034-01-15")
    coupon: float = Field(..., example=0.04)
    price: float = Field(100.0, example=100.0)
    frequency: str = Field("Annual", example="Annual")


class FitRequest(BaseModel):
    today: str = Field(..., example="2024-01-15")
    bonds: List[BondInput]
    method: str = Field("NelsonSiegel", example="NelsonSiegel")


class CurvePoint(BaseModel):
    tenor: str
    years: float
    date: str
    zero_rate: float      # percent
    discount_factor: float
    forward_rate: float   # percent


class BootstrapResponse(BaseModel):
    reference_date: str
    curve_type: str
    points: List[CurvePoint]


class FitResponse(BaseModel):
    reference_date: str
    method: str
    iterations: int
    parameters: Dict[str, float]
    points: List[CurvePoint]


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("/bootstrap", response_model=BootstrapResponse)
def bootstrap_curve(req: BootstrapRequest):
    try:
        today = _ql_date(req.today)
        ql.Settings.instance().evaluationDate = today

        calendar = ql.TARGET()
        settlement = calendar.advance(today, ql.Period(2, ql.Days))

        dc_deposit = ql.Actual360()
        dc_fixed   = ql.Thirty360(ql.Thirty360.BondBasis)

        helpers: list = []

        # --- Deposit helpers ---
        for dp in req.deposits:
            period = _PERIOD_MAP.get(dp.term.upper())
            if period is None:
                raise HTTPException(400, f"Unknown term '{dp.term}'")
            quote = ql.QuoteHandle(ql.SimpleQuote(dp.rate))
            h = ql.DepositRateHelper(quote, period, 2, calendar,
                                      ql.ModifiedFollowing, True, dc_deposit)
            helpers.append(h)

        # --- Swap helpers (6M Euribor floating leg) ---
        euribor6m = ql.Euribor6M()
        for sp in req.swaps:
            period = _PERIOD_MAP.get(sp.term.upper())
            if period is None:
                raise HTTPException(400, f"Unknown term '{sp.term}'")
            quote = ql.QuoteHandle(ql.SimpleQuote(sp.rate))
            h = ql.SwapRateHelper(
                quote, period, calendar,
                ql.Annual, ql.Unadjusted, dc_fixed,
                euribor6m,
            )
            helpers.append(h)

        if not helpers:
            raise HTTPException(400, "Must supply at least one deposit or swap rate.")

        interp = req.interpolation.lower()
        if interp == "loglinear":
            curve = ql.PiecewiseLogLinearDiscount(today, helpers, ql.Actual365Fixed())
        elif interp == "linear":
            curve = ql.PiecewiseLinearZero(today, helpers, ql.Actual365Fixed())
        elif interp == "cubicspline":
            curve = ql.PiecewiseCubicZero(today, helpers, ql.Actual365Fixed())
        else:
            raise HTTPException(400, f"Unknown interpolation '{req.interpolation}'")

        curve.enableExtrapolation()
        points = _sample_curve(curve, today)

        return BootstrapResponse(
            reference_date=_str_date(today),
            curve_type=f"Bootstrap/{req.interpolation}",
            points=[CurvePoint(**p) for p in points],
        )

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/fit", response_model=FitResponse)
def fit_curve(req: FitRequest):
    try:
        today = _ql_date(req.today)
        ql.Settings.instance().evaluationDate = today

        calendar = ql.TARGET()
        dc = ql.SimpleDayCounter()

        _freq_map = {
            "Annual": ql.Annual,
            "Semiannual": ql.Semiannual,
            "Quarterly": ql.Quarterly,
        }

        helpers = []
        for b in req.bonds:
            maturity = _ql_date(b.maturity)
            freq = _freq_map.get(b.frequency, ql.Annual)
            schedule = ql.Schedule(
                today, maturity,
                ql.Period(freq), calendar,
                ql.Unadjusted, ql.Unadjusted,
                ql.DateGeneration.Forward, False,
            )
            price_quote = ql.QuoteHandle(ql.SimpleQuote(b.price))
            h = ql.FixedRateBondHelper(
                price_quote,
                0,           # settlement days
                100.0,
                schedule,
                [b.coupon],
                dc,
                ql.Unadjusted,
            )
            helpers.append(h)

        if not helpers:
            raise HTTPException(400, "Must supply at least one bond.")

        method_name = req.method
        if method_name == "NelsonSiegel":
            fitting = ql.NelsonSiegelFitting()
        elif method_name == "Svensson":
            fitting = ql.SvenssonFitting()
        elif method_name == "ExponentialSplines":
            fitting = ql.ExponentialSplinesFitting(True)
        elif method_name == "CubicBSplines":
            knots = [-30.0, -20.0, 0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 40.0, 50.0]
            fitting = ql.CubicBSplinesFitting(knots, True)
        elif method_name == "SimplePolynomial":
            fitting = ql.SimplePolynomialFitting(3, True)
        else:
            raise HTTPException(400, f"Unknown method '{method_name}'. "
                                     "Valid: NelsonSiegel, Svensson, ExponentialSplines, CubicBSplines, SimplePolynomial")

        fitted_curve = ql.FittedBondDiscountCurve(
            0, calendar, helpers, dc, fitting,
            1.0e-10, 5000,
        )
        fitted_curve.enableExtrapolation()

        iterations = fitted_curve.fitResults().numberOfIterations()
        coeffs = fitted_curve.fitResults().solution()
        params = {f"c{i}": round(float(coeffs[i]), 8) for i in range(len(coeffs))}

        points = _sample_curve(fitted_curve, today)

        return FitResponse(
            reference_date=_str_date(today),
            method=method_name,
            iterations=iterations,
            parameters=params,
            points=[CurvePoint(**p) for p in points],
        )

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

"""
backend/services/edgar.py
─────────────────────────
SEC EDGAR + TreasuryDirect pipeline — importable API version of
tools/nport_to_positions.py.

Public entry point:

    result = fetch_nport_positions(
        ticker    = "VGLT",
        portfolio = "VGLT",
        enrich_td = True,
        log       = lambda msg: ...,   # optional progress callback
    )
    # result = {fund_name, report_date, accession, rows: [dict], skipped: int}

All network I/O is synchronous (requests).  Call via asyncio.to_thread
from async FastAPI endpoints, or run directly from CLI code.

In-process TreasuryDirect cache (_td_cache) persists for the server
lifetime, so repeated ticker loads or re-runs within one session skip
already-fetched CUSIPs.
"""

from __future__ import annotations

import re
import time
from datetime import date, datetime
from typing import Callable, Optional
import xml.etree.ElementTree as ET

import requests


# ─── Constants ────────────────────────────────────────────────────────────────

EDGAR_UA      = "QuantLib-GUI-Research kr560079@gmail.com"
EDGAR_HEADERS = {"User-Agent": EDGAR_UA, "Accept-Encoding": "gzip, deflate"}

EDGAR_MF_TICKERS = "https://www.sec.gov/files/company_tickers_mf.json"
EDGAR_SUBMISSIONS = "https://data.sec.gov/submissions"
EDGAR_ARCHIVE     = "https://www.sec.gov/Archives/edgar"
TD_SEARCH         = "https://www.treasurydirect.gov/TA_WS/securities/search"

SLEEP_EDGAR = 0.15   # ≈6 req/sec — EDGAR hard limit 10/sec
SLEEP_TD    = 0.12   # TreasuryDirect polite rate

# Column order — must match backend/routers/positions.py CSV_COLUMNS exactly
CSV_COLUMNS = [
    "bond_type", "label", "isin", "cusip", "ticker",
    "issue_date", "maturity_date", "face_amount", "redemption", "settlement_days",
    "coupon_rate", "frequency", "day_count", "business_day_convention",
    "real_coupon_rate", "base_cpi", "observation_lag_months",
    "portfolio_name", "position_date", "quantity",
    "pricing_mode", "flat_rate",
    "purchase_date", "purchase_clean_price",
    "purchase_real_clean_price", "purchase_inflation_factor",
    "current_cpi", "flat_inflation_rate", "real_discount_rate", "notes",
]

# In-process cache: persists for server lifetime — avoids re-fetching same CUSIPs
_td_cache: dict[str, dict] = {}


# ─── Public API ───────────────────────────────────────────────────────────────

def fetch_nport_positions(
    ticker: str,
    portfolio: str,
    enrich_td: bool = True,
    log: Optional[Callable[[str], None]] = None,
) -> dict:
    """
    Run the full EDGAR pipeline for *ticker*.

    Returns::

        {
            "fund_name":   str,
            "report_date": str,          # YYYY-MM-DD period end
            "accession":   str,          # EDGAR accession number
            "rows":        list[dict],   # ready for _row_to_bond_position()
            "skipped":     int,          # holdings dropped (no maturity_date)
        }

    Raises ``RuntimeError`` on lookup / parse failures so the caller can
    translate to an HTTP 422.  All network I/O is synchronous; wrap with
    ``asyncio.to_thread`` in async contexts.
    """
    _log = log or (lambda _: None)

    # 1 — ticker → CIK + seriesId
    _log(f"[SEC] Resolving ticker {ticker!r} ...")
    cik, series_id = _resolve_ticker(ticker)
    _log(f"[SEC] CIK={cik}  seriesId={series_id}")

    # 2 — seriesId → accession + xml_url
    _log(f"[EDGAR] Searching for NPORT-P filing ...")
    accession, xml_url = _find_nport_accession(cik, series_id, _log)
    _log(f"[EDGAR] Found accession {accession}")

    # 3 — parse NPORT-P XML
    _log(f"[EDGAR] Downloading NPORT-P XML ...")
    fund_name, report_date, holdings = _parse_nport(xml_url)
    _log(f"[NPORT] {fund_name!r} | Period: {report_date} | DBT holdings: {len(holdings)}")

    # 4 — enrich + map
    rows, skipped = [], 0
    for i, h in enumerate(holdings, 1):
        cusip = h.get("cusip") or ""
        td: dict = {}
        if enrich_td and cusip:
            _log(f"[TD] [{i}/{len(holdings)}] {cusip}  {h['name'][:45]}")
            td = _enrich_treasurydirect(cusip)
        row = _to_row(h, td, portfolio, report_date, ticker)
        if row is None:
            skipped += 1
        else:
            rows.append(row)

    _log(f"[DONE] {len(rows)} positions ready  ({skipped} skipped)")
    return {
        "fund_name":   fund_name,
        "report_date": report_date,
        "accession":   accession,
        "rows":        rows,
        "skipped":     skipped,
    }


# ─── Pipeline steps ───────────────────────────────────────────────────────────

def _resolve_ticker(ticker: str) -> tuple[str, str]:
    r = _get(EDGAR_MF_TICKERS)
    data = r.json()
    fields, rows = data["fields"], data["data"]
    tu = ticker.upper()
    for row in rows:
        d = dict(zip(fields, row))
        if d.get("symbol", "").upper() == tu:
            return str(d["cik"]), d["seriesId"]
    raise RuntimeError(
        f"Ticker '{ticker}' not found in SEC company_tickers_mf.json. "
        "Check spelling or verify it is an SEC-registered ETF/mutual fund."
    )


def _find_nport_accession(
    cik: str, series_id: str, log: Callable
) -> tuple[str, str]:
    cik_padded = cik.zfill(10)
    r   = _get(f"{EDGAR_SUBMISSIONS}/CIK{cik_padded}.json")
    sub = r.json()

    filings = sub.get("filings", {}).get("recent", {})
    forms = filings.get("form",            [])
    accns = filings.get("accessionNumber", [])
    dates = filings.get("filingDate",      [])

    nport_list = [
        (d, a) for f, d, a in zip(forms, dates, accns)
        if f in ("NPORT-P", "NPORT-P/A")
    ]
    if not nport_list:
        raise RuntimeError(f"No NPORT-P filings found for CIK {cik}.")

    latest_date = nport_list[0][0]
    batch       = [(d, a) for d, a in nport_list if d == latest_date]
    log(f"[EDGAR] Probing {len(batch)} NPORT-P filings from {latest_date} ...")

    for _d, acc in batch:
        xml_url, _ = _probe_series(
            f"{EDGAR_ARCHIVE}/data/{cik}/{acc.replace('-','')}/primary_doc.xml",
            series_id,
        )
        if xml_url:
            return acc, xml_url

    # Fall back to older batches (up to 60 filings ≈ 6 months)
    log("[EDGAR] Not in latest batch — searching older filings ...")
    for _d, acc in [(d, a) for d, a in nport_list if d != latest_date][:60]:
        xml_url, _ = _probe_series(
            f"{EDGAR_ARCHIVE}/data/{cik}/{acc.replace('-','')}/primary_doc.xml",
            series_id,
        )
        if xml_url:
            return acc, xml_url

    raise RuntimeError(
        f"Could not find NPORT-P for seriesId={series_id} in recent filings of CIK {cik}. "
        "The series may be under a different trust."
    )


def _probe_series(url: str, target: str) -> tuple[Optional[str], str]:
    """Stream first 2 KB of XML to read seriesId from headerData."""
    time.sleep(SLEEP_EDGAR)
    try:
        r = requests.get(url, headers=EDGAR_HEADERS, timeout=15, stream=True)
        if r.status_code != 200:
            r.close()
            return None, f"HTTP {r.status_code}"
        chunk = b""
        for c in r.iter_content(chunk_size=1024):
            chunk += c
            if len(chunk) >= 2048:
                break
        r.close()
        m = re.search(r"<seriesId>(\w+)</seriesId>",
                      chunk.decode("utf-8", errors="ignore"))
        found = m.group(1) if m else "?"
        return (url, found) if found == target else (None, found)
    except Exception as exc:
        return None, f"ERR:{exc}"


def _parse_nport(xml_url: str) -> tuple[str, str, list[dict]]:
    """Download full NPORT-P XML and extract DBT (debt) holdings."""
    r    = _get(xml_url, timeout=180)
    root = ET.fromstring(r.content)

    m   = re.match(r"\{(.+?)\}", root.tag)
    ns  = m.group(1) if m else ""
    pfx = f"{{{ns}}}" if ns else ""

    def tag(n: str) -> str:
        return f"{pfx}{n}"

    def txt(parent, *names) -> Optional[str]:
        if parent is None:
            return None
        for n in names:
            el = parent.find(tag(n))
            if el is not None and el.text:
                return el.text.strip()
        return None

    def flt(parent, n: str) -> Optional[float]:
        v = txt(parent, n)
        return float(v) if v else None

    gen       = root.find(f".//{tag('genInfo')}")
    fund_name = txt(gen, "seriesName") or txt(gen, "regName") or "Unknown"
    report_dt = txt(gen, "repPdDate") or date.today().isoformat()

    container = root.find(f".//{tag('invstOrSecs')}")
    if container is None:
        return fund_name, report_dt, []

    holdings: list[dict] = []
    for sec in container.findall(tag("invstOrSec")):
        if txt(sec, "assetCat") != "DBT":
            continue

        name  = txt(sec, "name")  or ""
        title = txt(sec, "title") or name

        # CUSIP: direct child of <invstOrSec>
        cusip_raw = txt(sec, "cusip")
        cusip     = cusip_raw if cusip_raw and cusip_raw.upper() != "N/A" else None

        # ISIN: attribute of <isin> inside <identifiers>
        ids     = sec.find(tag("identifiers"))
        isin_el = ids.find(tag("isin")) if ids is not None else None
        isin    = isin_el.get("value") if isin_el is not None else None

        if not cusip and not isin:
            continue

        debt = sec.find(tag("debtSec"))
        holdings.append({
            "name":            name,
            "title":           title,
            "cusip":           cusip,
            "isin":            isin,
            "balance":         flt(sec, "balance"),
            "coupon_kind":     txt(debt, "couponKind")    if debt is not None else None,
            "coupon_rate_pct": flt(debt, "annualizedRt")  if debt is not None else None,
            "maturity_date":   txt(debt, "maturityDt")    if debt is not None else None,
            "issuer_cat":      txt(sec, "issuerCat") or "",
            "inv_country":     txt(sec, "invCountry") or "",
            "is_tips": any(
                kw in (name + " " + title).upper()
                for kw in ("TIPS", "INFLATION PROTECTED", "INFLATION-PROTECTED")
            ),
        })

    return fund_name, report_dt, holdings


def _enrich_treasurydirect(cusip: str) -> dict:
    """Call TreasuryDirect Auction API.  Results are cached in-process."""
    if cusip in _td_cache:
        return _td_cache[cusip]

    time.sleep(SLEEP_TD)
    try:
        r = requests.get(
            TD_SEARCH,
            params={"cusip": cusip, "format": "json"},
            headers={"User-Agent": EDGAR_UA},
            timeout=15,
        )
        r.raise_for_status()
        results = r.json()
    except Exception:
        _td_cache[cusip] = {}
        return {}

    if not results:
        _td_cache[cusip] = {}
        return {}

    # Pick the original issue (earliest issueDate) across reopenings
    original = min(
        results,
        key=lambda x: x.get("issueDate") or x.get("datedDate") or "9999-99-99",
    )
    td = {
        "issue_date":      _nd(original.get("issueDate") or original.get("datedDate")),
        "maturity_date":   _nd(original.get("maturityDate")),
        "coupon_rate_pct": _sf(original.get("interestRate") or original.get("couponRate")),
        "security_type":   original.get("securityType"),
        "security_term":   original.get("term"),
    }
    _td_cache[cusip] = td
    return td


def _to_row(
    h: dict, td: dict, portfolio: str, report_date: str, fund_ticker: str
) -> Optional[dict]:
    """Map one NPORT holding + TreasuryDirect data to a bond_positions CSV row."""
    sec_type = (td.get("security_type") or "").upper()

    if h["is_tips"] or sec_type == "TIPS":
        bond_type = "tips"
    elif (h["coupon_rate_pct"] or 0.0) == 0.0 and h["coupon_kind"] != "Fixed":
        bond_type = "zero"
    else:
        bond_type = "fixed"

    coupon_pct = h["coupon_rate_pct"]
    if coupon_pct is None:
        coupon_pct = td.get("coupon_rate_pct")
    coupon_dec = coupon_pct / 100.0 if coupon_pct is not None else None

    issue_date    = td.get("issue_date")
    maturity_date = _nd(h["maturity_date"] or td.get("maturity_date"))
    if not maturity_date:
        return None

    is_ust      = h["issuer_cat"] in ("UST", "USGA")
    frequency   = "Semiannual"
    day_count   = "ActualActual"    if is_ust else "Thirty360"
    bdc         = "Unadjusted"      if is_ust else "ModifiedFollowing"
    settle_days = "1"               if is_ust else "2"

    short = (h["title"] or h["name"])[:40].strip()
    label = (
        f"{short} {coupon_pct:.4g}% {maturity_date}"
        if coupon_pct is not None else f"{short} {maturity_date}"
    )

    if bond_type == "tips":
        reg_coupon  = ""
        real_coupon = f"{coupon_dec:.6f}" if coupon_dec is not None else ""
        obs_lag     = "3"
    else:
        reg_coupon  = f"{coupon_dec:.6f}" if coupon_dec is not None else ""
        real_coupon = ""
        obs_lag     = ""

    quantity = f"{h['balance']:.2f}" if h["balance"] is not None else ""

    row = {col: "" for col in CSV_COLUMNS}
    row.update({
        "bond_type":               bond_type,
        "label":                   label,
        "isin":                    h["isin"]  or "",
        "cusip":                   h["cusip"] or "",
        "ticker":                  fund_ticker,
        "issue_date":              issue_date or "",
        "maturity_date":           maturity_date,
        "face_amount":             "100",
        "redemption":              "100",
        "settlement_days":         settle_days,
        "coupon_rate":             reg_coupon,
        "frequency":               frequency,
        "day_count":               day_count,
        "business_day_convention": bdc,
        "real_coupon_rate":        real_coupon,
        "observation_lag_months":  obs_lag,
        "portfolio_name":          portfolio,
        "position_date":           report_date,
        "quantity":                quantity,
        "pricing_mode":            "rate",
        "notes":                   h["issuer_cat"],
    })
    return row


# ─── HTTP helpers ─────────────────────────────────────────────────────────────

def _get(url: str, params=None, timeout: int = 30) -> requests.Response:
    """Polite GET with EDGAR rate-limiting and retry on transient errors."""
    time.sleep(SLEEP_EDGAR)
    last_exc: Exception = RuntimeError("Unknown HTTP error")
    for attempt in range(3):
        try:
            r = requests.get(
                url, params=params, headers=EDGAR_HEADERS, timeout=timeout
            )
            if r.status_code == 429:
                wait = 5 * (attempt + 1)
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r
        except requests.RequestException as exc:
            last_exc = exc
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    raise last_exc


# ─── Date / float helpers ─────────────────────────────────────────────────────

def _nd(v) -> Optional[str]:
    """Normalise any date string to YYYY-MM-DD; return None for blanks."""
    if v is None:
        return None
    v = str(v).strip()
    if not v or v.lower() in ("null", "none", "n/a"):
        return None
    dp = v[:10]
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y%m%d"):
        try:
            return datetime.strptime(dp, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return dp


def _sf(v) -> Optional[float]:
    if v is None:
        return None
    s = str(v).strip()
    if s in ("", "null", "none", "n/a"):
        return None
    try:
        return float(s)
    except (ValueError, TypeError):
        return None

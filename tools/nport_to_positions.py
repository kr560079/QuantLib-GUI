#!/usr/bin/env python3
"""
nport_to_positions.py
---------------------
Fetch an ETF's latest NPORT-P filing from SEC EDGAR, filter to debt
securities (assetCat = DBT), enrich with TreasuryDirect issue dates,
and write bond_positions.csv ready for upload to the QuantLib-GUI
positions endpoint.

Dependencies:  requests  (pip install requests)

Usage:
    python tools/nport_to_positions.py VGLT
    python tools/nport_to_positions.py VGLT --portfolio VGLT_2025
    python tools/nport_to_positions.py VGLT --out vglt.csv
    python tools/nport_to_positions.py VGLT --no-treasurydirect
    python tools/nport_to_positions.py VGLT --cache td_cache.json

How it works
------------
1. SEC company_tickers_mf.json  → maps ticker to CIK + seriesId
2. data.sec.gov/submissions/    → lists recent NPORT-P accession numbers
3. Stream-read first 2 KB of each XML to match the seriesId (trusts file
   one NPORT-P per series on the same date — fast to identify the right one)
4. Download + parse the full NPORT-P XML; filter to assetCat=DBT holdings
5. TreasuryDirect Auction API   → enrich each CUSIP with issue_date
6. Write bond_positions.csv

SEC EDGAR imposes a 10 req/sec rate limit and requires an identifiable
User-Agent.  Both are handled automatically.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Optional
import xml.etree.ElementTree as ET

import requests


# ─── Configuration ────────────────────────────────────────────────────────────

EDGAR_UA = "QuantLib-GUI-Research kr560079@gmail.com"

EDGAR_HEADERS = {
    "User-Agent": EDGAR_UA,
    "Accept-Encoding": "gzip, deflate",
}

EDGAR_MF_TICKERS = "https://www.sec.gov/files/company_tickers_mf.json"
EDGAR_SUBMISSIONS = "https://data.sec.gov/submissions"
EDGAR_ARCHIVE     = "https://www.sec.gov/Archives/edgar"
TD_SEARCH         = "https://www.treasurydirect.gov/TA_WS/securities/search"

SLEEP_EDGAR = 0.15   # ≈6 req/sec — EDGAR hard limit is 10/sec
SLEEP_TD    = 0.12   # TreasuryDirect; polite default

# CSV columns — must match backend/routers/positions.py CSV_COLUMNS exactly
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


# ─── Step 1 — Resolve ticker → CIK + seriesId ────────────────────────────────

def resolve_ticker(ticker: str) -> tuple[str, str]:
    """
    Download SEC company_tickers_mf.json and find the CIK and seriesId
    for the given ETF ticker.

    Returns (cik_str, series_id) where cik_str is un-padded (e.g. "1021882").
    Raises RuntimeError if the ticker is not found.
    """
    print(f"[SEC] Resolving ticker {ticker!r} via company_tickers_mf.json ...")
    r = _edgar_get(EDGAR_MF_TICKERS)
    data = r.json()

    fields = data["fields"]     # ['cik', 'seriesId', 'classId', 'symbol']
    rows   = data["data"]

    ticker_upper = ticker.upper()
    for row in rows:
        d = dict(zip(fields, row))
        if d.get("symbol", "").upper() == ticker_upper:
            cik       = str(d["cik"])
            series_id = d["seriesId"]
            print(f"[SEC] CIK={cik}  seriesId={series_id}  classId={d.get('classId')}")
            return cik, series_id

    raise RuntimeError(
        f"Ticker '{ticker}' not found in SEC company_tickers_mf.json.\n"
        "  This file covers registered mutual fund / ETF share classes.\n"
        "  Check the ticker spelling or verify it is registered with the SEC."
    )


# ─── Step 2 — Find the NPORT-P accession number for this series ───────────────

def find_nport_accession(cik: str, series_id: str) -> tuple[str, str]:
    """
    Use the EDGAR submissions API to list recent NPORT-P filings for *cik*,
    then stream-read the first ~2 KB of each filing's XML to find the one
    whose <seriesId> matches *series_id*.

    Returns (accession_no_dashed, xml_url).
    """
    cik_padded = cik.zfill(10)
    sub_url    = f"{EDGAR_SUBMISSIONS}/CIK{cik_padded}.json"

    print(f"[EDGAR] Fetching submissions for CIK {cik_padded} ...")
    r = _edgar_get(sub_url)
    sub = r.json()
    trust_name = sub.get("name", cik)

    filings = sub.get("filings", {}).get("recent", {})
    forms   = filings.get("form",            [])
    accns   = filings.get("accessionNumber", [])
    dates   = filings.get("filingDate",      [])

    # Collect all NPORT-P filings, newest first
    nport_list = [
        (d, a) for f, d, a in zip(forms, dates, accns)
        if f in ("NPORT-P", "NPORT-P/A")
    ]
    if not nport_list:
        raise RuntimeError(
            f"No NPORT-P filings found for CIK {cik} ({trust_name})."
        )

    # Only search the most recent filing batch (filings on the same date).
    # Fund families typically file all their series' NPORT-Ps on the same day.
    latest_date = nport_list[0][0]
    batch = [(d, a) for d, a in nport_list if d == latest_date]

    print(
        f"[EDGAR] Trust: {trust_name!r} | "
        f"Searching {len(batch)} NPORT-P filings from {latest_date} for seriesId={series_id} ..."
    )

    for i, (d, acc) in enumerate(batch, 1):
        acc_plain = acc.replace("-", "")
        url = f"{EDGAR_ARCHIVE}/data/{cik}/{acc_plain}/primary_doc.xml"

        xml_url, found_series = _probe_series(url, series_id)
        if xml_url:
            print(f"[EDGAR] OK  Found {acc}  ({found_series!r})")
            return acc, xml_url

        print(f"  [{i}/{len(batch)}] {acc} — {found_series!r}")

    # Series not in the latest batch — search older batches (up to ~6 months back)
    print("[EDGAR] Series not in latest batch. Searching older filings ...")
    remaining = [(d, a) for d, a in nport_list if d != latest_date]
    for d, acc in remaining[:60]:          # cap at 60 older filings
        acc_plain = acc.replace("-", "")
        url = f"{EDGAR_ARCHIVE}/data/{cik}/{acc_plain}/primary_doc.xml"
        xml_url, found_series = _probe_series(url, series_id)
        if xml_url:
            print(f"[EDGAR] OK  Found {acc} ({d})  ({found_series!r})")
            return acc, xml_url

    raise RuntimeError(
        f"Could not find an NPORT-P for seriesId={series_id} within the "
        f"recent filings of CIK {cik} ({trust_name}).\n"
        "The series may be filed under a different trust, or no public filing "
        "is available in the recent submissions window."
    )


def _probe_series(url: str, target_series_id: str) -> tuple[Optional[str], str]:
    """
    Stream-read the first 2 KB of the XML at *url*.
    Extract <seriesId> from <headerData><filerInfo><seriesClassInfo>.
    If it matches *target_series_id*, return (url, found_series_id).
    Otherwise return (None, found_series_id).
    """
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

        text = chunk.decode("utf-8", errors="ignore")

        # The <seriesId> in headerData appears within the first ~500 bytes
        m = re.search(r"<seriesId>(\w+)</seriesId>", text)
        found = m.group(1) if m else "?"

        if found == target_series_id:
            return url, found
        return None, found

    except Exception as exc:
        return None, f"ERROR:{exc}"


# ─── Step 3 — Download and parse the full NPORT-P XML ────────────────────────

def parse_nport(xml_url: str) -> tuple[str, str, list[dict]]:
    """
    Download and parse NPORT-P XML.

    Returns (series_name, report_date, debt_holdings).

    Each holding dict has:
        name, title, cusip, isin, balance, coupon_kind, coupon_rate_pct,
        maturity_date, issuer_cat, inv_country, is_tips
    """
    print(f"[EDGAR] Downloading full NPORT-P XML ...")
    r = _edgar_get(xml_url, timeout=180)

    root = ET.fromstring(r.content)

    # Detect XML namespace from root tag
    ns_match = re.match(r"\{(.+?)\}", root.tag)
    ns  = ns_match.group(1) if ns_match else ""
    pfx = f"{{{ns}}}" if ns else ""

    def tag(name: str) -> str:
        return f"{pfx}{name}"

    def txt(parent: Optional[ET.Element], *names: str) -> Optional[str]:
        if parent is None:
            return None
        for name in names:
            el = parent.find(tag(name))
            if el is not None and el.text:
                return el.text.strip()
        return None

    def flt(parent: Optional[ET.Element], name: str) -> Optional[float]:
        v = txt(parent, name)
        return float(v) if v is not None else None

    # ── Fund metadata ─────────────────────────────────────────────────────────
    # genInfo is nested under <formData>, so use recursive .// search
    gen       = root.find(f".//{tag('genInfo')}")
    fund_name = txt(gen, "seriesName") or txt(gen, "regName") or "Unknown"
    report_dt = txt(gen, "repPdDate") or date.today().isoformat()

    # ── Holdings ──────────────────────────────────────────────────────────────
    holdings: list[dict] = []
    # invstOrSecs is nested under <formData> — use recursive search
    container = root.find(f".//{tag('invstOrSecs')}")
    if container is None:
        print("[WARN] <invstOrSecs> not found — empty fund or unsupported schema.")
        return fund_name, report_dt, holdings

    for sec in container.findall(tag("invstOrSec")):
        if txt(sec, "assetCat") != "DBT":
            continue

        name       = txt(sec, "name") or ""
        title      = txt(sec, "title") or name
        issuer_cat = txt(sec, "issuerCat") or ""
        inv_cty    = txt(sec, "invCountry") or ""
        balance    = flt(sec, "balance")          # face/par value held (USD)

        # CUSIP is a direct child of <invstOrSec>, not inside <identifiers>
        cusip_raw = txt(sec, "cusip")
        cusip = cusip_raw if cusip_raw and cusip_raw.upper() != "N/A" else None

        # ISIN lives inside <identifiers> as an attribute: <isin value="..."/>
        ids     = sec.find(tag("identifiers"))
        isin_el = ids.find(tag("isin")) if ids is not None else None
        isin    = (
            (isin_el.get("value") or txt(isin_el, "."))   # attr first, then text
            if isin_el is not None else None
        )

        if not cusip and not isin:
            print(f"  [SKIP] No CUSIP/ISIN: {name!r}")
            continue

        debt        = sec.find(tag("debtSec"))
        coupon_kind = txt(debt, "couponKind") if debt is not None else None
        coupon_pct  = flt(debt, "annualizedRt") if debt is not None else None
        maturity    = txt(debt, "maturityDt")   if debt is not None else None

        name_upper = (name + " " + title).upper()
        is_tips = any(
            kw in name_upper
            for kw in ("TIPS", "INFLATION PROTECTED", "INFLATION-PROTECTED")
        )

        holdings.append({
            "name":            name,
            "title":           title,
            "cusip":           cusip,
            "isin":            isin,
            "balance":         balance,         # face amount held (USD)
            "coupon_kind":     coupon_kind,     # "Fixed" / "Floating" / …
            "coupon_rate_pct": coupon_pct,      # annual rate in % (4.5 = 4.5%)
            "maturity_date":   maturity,        # "YYYY-MM-DD"
            "issuer_cat":      issuer_cat,      # UST / ABST / MBS / CORP / …
            "inv_country":     inv_cty,
            "is_tips":         is_tips,
        })

    print(f"[NPORT] {fund_name!r} | Period: {report_dt} | DBT holdings: {len(holdings)}")
    return fund_name, report_dt, holdings


# ─── Step 4 — TreasuryDirect enrichment ──────────────────────────────────────

_td_cache: dict[str, dict] = {}


def load_td_cache(path: Path) -> None:
    if path.exists():
        with open(path, encoding="utf-8") as f:
            _td_cache.update(json.load(f))
        print(f"[TD] Loaded {len(_td_cache)} cached entries from {path}")


def save_td_cache(path: Path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(_td_cache, f, indent=2)
    print(f"[TD] Saved {len(_td_cache)} entries to {path}")


def enrich_treasurydirect(cusip: str) -> dict:
    """
    Call TreasuryDirect Auction API for *cusip*.

    Returns a dict (all values may be None):
        issue_date, maturity_date, coupon_rate_pct, security_type, security_term
    """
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
    except Exception as exc:
        print(f"    [TD WARN] {cusip}: {exc}")
        _td_cache[cusip] = {}
        return {}

    if not results:
        _td_cache[cusip] = {}
        return {}

    # Multiple results = original issue + reopenings.
    # We want the *original* (earliest issue date).
    def _issue_key(item: dict) -> str:
        return item.get("issueDate") or item.get("datedDate") or "9999-99-99"

    original = min(results, key=_issue_key)

    td = {
        "issue_date":      _norm_date(
            original.get("issueDate") or original.get("datedDate")
        ),
        "maturity_date":   _norm_date(original.get("maturityDate")),
        "coupon_rate_pct": _safe_float(
            original.get("interestRate") or original.get("couponRate")
        ),
        "security_type":   original.get("securityType"),   # Note/Bond/TIPS/Bill/FRN
        "security_term":   original.get("term"),            # 30-Year / 10-Year / …
    }
    _td_cache[cusip] = td
    return td


# ─── Step 5 — Map one holding → CSV row ──────────────────────────────────────

def to_csv_row(
    h: dict,
    td: dict,
    portfolio: str,
    report_date: str,
    fund_ticker: str,
) -> Optional[dict]:
    """
    Combine NPORT holding with TreasuryDirect data into a bond_positions row.
    Returns None if critical fields (maturity_date) are missing.
    """

    # ── Bond type ──────────────────────────────────────────────────────────────
    sec_type = (td.get("security_type") or "").upper()
    if h["is_tips"] or sec_type == "TIPS":
        bond_type = "tips"
    elif (h["coupon_rate_pct"] or 0.0) == 0.0 and h["coupon_kind"] != "Fixed":
        bond_type = "zero"
    else:
        bond_type = "fixed"

    # ── Coupon rate (decimal) ─────────────────────────────────────────────────
    # NPORT annualizedRt and TD interestRate are both in percent.
    coupon_pct = h["coupon_rate_pct"]
    if coupon_pct is None:
        coupon_pct = td.get("coupon_rate_pct")
    coupon_dec = coupon_pct / 100.0 if coupon_pct is not None else None

    # ── Dates ──────────────────────────────────────────────────────────────────
    issue_date    = td.get("issue_date")
    maturity_date = _norm_date(h["maturity_date"] or td.get("maturity_date"))

    if not maturity_date:
        print(
            f"  [SKIP] No maturity date — CUSIP {h['cusip']!r}  {h['name']!r}"
        )
        return None

    # ── Issuer-specific defaults ───────────────────────────────────────────────
    is_ust = h["issuer_cat"] in ("UST", "USGA")

    if is_ust:
        frequency   = "Semiannual"
        day_count   = "ActualActual"
        bdc         = "Unadjusted"
        settle_days = "1"            # US Treasuries: T+1 since May 28 2024
    else:
        frequency   = "Semiannual"
        day_count   = "Thirty360"
        bdc         = "ModifiedFollowing"
        settle_days = "2"

    # ── Label ──────────────────────────────────────────────────────────────────
    short = (h["title"] or h["name"])[:40].strip()
    label = (
        f"{short} {coupon_pct:.4g}% {maturity_date}"
        if coupon_pct is not None
        else f"{short} {maturity_date}"
    )

    # ── TIPS-specific columns ─────────────────────────────────────────────────
    if bond_type == "tips":
        reg_coupon  = ""
        real_coupon = f"{coupon_dec:.6f}" if coupon_dec is not None else ""
        obs_lag     = "3"
    else:
        reg_coupon  = f"{coupon_dec:.6f}" if coupon_dec is not None else ""
        real_coupon = ""
        obs_lag     = ""

    # ── Quantity = face value held (USD) from NPORT <balance> ─────────────────
    # face_amount=100 (standard bond denomination), quantity=balance.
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

def _edgar_get(
    url: str,
    params: Optional[dict] = None,
    timeout: int = 30,
) -> requests.Response:
    """Polite GET with rate-limiting, retry on 429/5xx, and EDGAR User-Agent."""
    time.sleep(SLEEP_EDGAR)
    last_exc: Exception = RuntimeError("Unknown error")
    for attempt in range(3):
        try:
            r = requests.get(
                url, params=params, headers=EDGAR_HEADERS, timeout=timeout
            )
            if r.status_code == 429:
                wait = 5 * (attempt + 1)
                print(f"  [RATE LIMIT] Sleeping {wait}s ...")
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r
        except requests.HTTPError as exc:
            last_exc = exc
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
        except requests.RequestException as exc:
            last_exc = exc
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    raise last_exc


# ─── Utilities ────────────────────────────────────────────────────────────────

def _norm_date(v) -> Optional[str]:
    """Normalize various date formats to YYYY-MM-DD; return None for blanks."""
    if v is None:
        return None
    v = str(v).strip()
    if not v or v.lower() in ("null", "none", "n/a"):
        return None
    date_part = v[:10]   # handles "2024-02-15T00:00:00" → "2024-02-15"
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y%m%d"):
        try:
            return datetime.strptime(date_part, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return date_part


def _safe_float(v) -> Optional[float]:
    if v is None:
        return None
    s = str(v).strip()
    if s in ("", "null", "none", "n/a"):
        return None
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


# ─── Main ─────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("ticker",
                        help="ETF ticker symbol (e.g. VGLT, TLT, IEF)")
    parser.add_argument("--portfolio", default=None,
                        help="Portfolio name written to CSV (default: ticker)")
    parser.add_argument("--out", default=None, metavar="FILE",
                        help="Output CSV path (default: {ticker}_positions.csv)")
    parser.add_argument("--no-treasurydirect", action="store_true",
                        help="Skip TreasuryDirect lookups (faster, no issue_date)")
    parser.add_argument("--cache", default=None, metavar="FILE",
                        help="JSON file to persist TreasuryDirect results across runs")
    args = parser.parse_args()

    ticker    = args.ticker.upper()
    portfolio = args.portfolio or ticker
    out_path  = Path(args.out or f"{ticker.lower()}_positions.csv")
    cache_path = Path(args.cache) if args.cache else None

    # ── Load TD cache ─────────────────────────────────────────────────────────
    if cache_path and not args.no_treasurydirect:
        load_td_cache(cache_path)

    # ── Step 1: resolve ticker → CIK + seriesId ───────────────────────────────
    cik, series_id = resolve_ticker(ticker)

    # ── Step 2: find NPORT-P accession for this series ────────────────────────
    accession, xml_url = find_nport_accession(cik, series_id)

    # ── Step 3: parse holdings ────────────────────────────────────────────────
    fund_name, report_date, holdings = parse_nport(xml_url)

    if not holdings:
        print("WARNING: No DBT (debt) holdings found in this filing.")
        sys.exit(0)

    # ── Step 4: enrich & map to CSV rows ──────────────────────────────────────
    rows:    list[dict] = []
    skipped: int        = 0
    n_tips = n_ust = n_corp = n_no_issue = 0

    for i, h in enumerate(holdings, 1):
        cusip = h.get("cusip") or ""
        td: dict = {}

        if not args.no_treasurydirect and cusip:
            print(
                f"  [{i:3d}/{len(holdings)}] "
                f"TD: {cusip}  {h['name'][:55]}"
            )
            td = enrich_treasurydirect(cusip)
        elif not cusip:
            print(f"  [{i:3d}/{len(holdings)}] No CUSIP — skipping TD lookup")

        row = to_csv_row(h, td, portfolio, report_date, ticker)
        if row is None:
            skipped += 1
            continue

        rows.append(row)
        if row["bond_type"] == "tips":
            n_tips += 1
        if h["issuer_cat"] in ("UST", "USGA"):
            n_ust += 1
        else:
            n_corp += 1
        if not row["issue_date"]:
            n_no_issue += 1

    # ── Step 5: write CSV ────────────────────────────────────────────────────
    if not rows:
        print("No valid rows to write. Exiting.")
        sys.exit(1)

    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    if cache_path and not args.no_treasurydirect:
        save_td_cache(cache_path)

    # ── Summary ──────────────────────────────────────────────────────────────
    print()
    print(f"Done: {len(rows)} positions written to:  {out_path}")
    print(f"   Skipped (no maturity):  {skipped}")
    print(f"   Fund:       {fund_name}")
    print(f"   Accession:  {accession}")
    print(f"   Period:     {report_date}")
    print(f"   Portfolio:  {portfolio}")
    print()
    print(f"   Bond breakdown:")
    print(f"     US Treasury / Agency:  {n_ust}")
    print(f"     of which TIPS:         {n_tips}")
    print(f"     Other / Corporate:     {n_corp - n_tips}")
    if n_no_issue:
        print(f"\n   NOTE: {n_no_issue} rows have blank issue_date "
              "(CUSIP not found in TreasuryDirect).")
    print()
    print("   Upload via:")
    print(f"     Positions tab -> 'Import CSV' -> select {out_path}")
    print(f"   or:  curl -X POST http://localhost:8765/api/positions/upload-csv \\")
    print(f"             -F 'file=@{out_path}'")


if __name__ == "__main__":
    main()

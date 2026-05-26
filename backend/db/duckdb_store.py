"""
DuckDB backend — automatic fallback for ClickHouse when offline / unconfigured.

DuckDB is an embedded, in-process analytical database.  It requires no
external server and persists data to a local file.

Architecture
------------
All DuckDB operations are synchronous (the DuckDB Python driver is not
async-native), so they are delegated to ``asyncio.to_thread``.  A single
persistent ``duckdb.DuckDBPyConnection`` is held for the lifetime of the
process, protected by a ``threading.Lock`` for thread safety.

SQL translation
---------------
The routers write ClickHouse-flavoured SQL (``%(name)s`` placeholders,
``quant.`` schema prefix, ``FINAL`` dedup keyword).  ``duck_execute`` and
``duck_query`` translate these to DuckDB-compatible SQL transparently.

Deduplication
-------------
ClickHouse uses ``ReplacingMergeTree`` to keep only the most-recent row
per primary key.  DuckDB stores every inserted row; ``duck_query`` wraps
SELECT statements on the history tables with a ``ROW_NUMBER()`` window to
return only the latest snapshot per key — equivalent to ``SELECT … FINAL``
in ClickHouse.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# ── Module-level state ───────────────────────────────────────────────────────
_DEFAULT_PATH   = Path("qlgui_local.duckdb")
_duck_path: Path | None = None
_duck_conn      = None           # duckdb.DuckDBPyConnection | None
_duck_lock      = threading.Lock()
_duck_available = False


# ════════════════════════════════════════════════════════════════════════════
# DDL — matches ClickHouse tables but in DuckDB syntax
# ════════════════════════════════════════════════════════════════════════════

_DDL_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS bond_price_history (
        price_date              DATE,
        priced_at               TIMESTAMP DEFAULT current_timestamp,
        bond_id                 INTEGER,
        position_id             INTEGER,
        portfolio_name          VARCHAR,
        bond_type               VARCHAR,
        bond_label              VARCHAR,
        pricing_mode            VARCHAR,
        curve_snapshot_id       INTEGER,
        face_amount             DOUBLE,
        quantity                DOUBLE,
        flat_rate               DOUBLE,
        purchase_clean_price    DOUBLE,
        purchase_real_clean_price DOUBLE,
        current_cpi             DOUBLE,
        flat_inflation_rate     DOUBLE,
        npv                     DOUBLE,
        clean_price             DOUBLE,
        dirty_price             DOUBLE,
        accrued_interest        DOUBLE,
        ytm                     DOUBLE,
        modified_duration       DOUBLE,
        convexity               DOUBLE,
        index_ratio                  DOUBLE,
        inflation_adjusted_principal DOUBLE,
        real_clean_price             DOUBLE,
        real_dirty_price             DOUBLE,
        real_ytm                     DOUBLE,
        projected_final_notional     DOUBLE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS portfolio_risk_history (
        metric_date             DATE,
        calculated_at           TIMESTAMP DEFAULT current_timestamp,
        portfolio_name          VARCHAR,
        curve_snapshot_id       INTEGER,
        bond_count              INTEGER,
        tips_count              INTEGER DEFAULT 0,
        total_face_amount       DOUBLE,
        total_npv               DOUBLE,
        total_dv01              DOUBLE,
        wavg_modified_duration  DOUBLE,
        wavg_convexity          DOUBLE,
        wavg_ytm                DOUBLE
    )
    """,
]


# ════════════════════════════════════════════════════════════════════════════
# SQL translation helpers
# ════════════════════════════════════════════════════════════════════════════

def _translate_select(query: str, params: dict) -> tuple[str, list]:
    """
    Translate a ClickHouse SELECT to DuckDB-compatible SQL.

    Transformations:
    1. Strip ``quant.`` schema prefix.
    2. Remove ``FINAL`` (ClickHouse dedup keyword, not needed in DuckDB).
    3. Replace ``%(name)s`` placeholders with ``?`` (positional).
    4. Extract param values in placeholder order.
    """
    query = query.replace("quant.", "")
    query = re.sub(r'\bFINAL\b', '', query, flags=re.IGNORECASE)

    # Extract named params in left-to-right order, then replace with ?
    names = re.findall(r'%\((\w+)\)s', query)
    query = re.sub(r'%\(\w+\)s', '?', query)
    values = [_adapt(params.get(n)) for n in names]

    return query, values


def _wrap_dedup(query: str, table: str) -> str:
    """
    Wrap a SELECT query with a ROW_NUMBER() window to return only the
    most-recent row per primary key — equivalent to ClickHouse FINAL.

    ``table`` is the bare table name (after schema stripping).
    """
    if table == "bond_price_history":
        partition = "price_date, bond_id, portfolio_name"
        order_by  = "priced_at DESC"
    elif table == "portfolio_risk_history":
        partition = "metric_date, portfolio_name"
        order_by  = "calculated_at DESC"
    else:
        return query   # no dedup needed for unknown tables

    return (
        f"WITH _raw AS ({query}), "
        f"_ranked AS (SELECT *, ROW_NUMBER() OVER "
        f"(PARTITION BY {partition} ORDER BY {order_by}) AS _rn FROM _raw) "
        f"SELECT * EXCLUDE (_rn) FROM _ranked WHERE _rn = 1 "
        f"ORDER BY {', '.join(partition.split(', ')[0:1])} DESC, {order_by}"
    )


def _adapt(v: Any) -> Any:
    """Convert Python objects to DuckDB-friendly values."""
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return v


_HISTORY_TABLES = {"bond_price_history", "portfolio_risk_history"}


def _detect_table(query: str) -> str | None:
    """Return the bare history table name if the query references one."""
    for t in _HISTORY_TABLES:
        if re.search(rf'\b{t}\b', query, re.IGNORECASE):
            return t
    return None


# ════════════════════════════════════════════════════════════════════════════
# INSERT helpers
# ════════════════════════════════════════════════════════════════════════════

def _build_insert(query: str, rows: list[dict]) -> tuple[str, list[list]]:
    """
    Convert a ClickHouse-style ``INSERT INTO quant.t (c1,c2) VALUES`` +
    list-of-dicts into a DuckDB ``INSERT INTO t (c1,c2) VALUES (?,?)``
    + list of value lists.

    If the INSERT has an explicit column list, it is preserved and used
    to order the values.  Otherwise the dict keys from the first row are
    used as the column list.
    """
    # Strip schema prefix
    query = query.replace("quant.", "").strip().rstrip(";")

    col_match = re.search(r'INSERT\s+INTO\s+\w+\s*\(([^)]+)\)', query, re.IGNORECASE)
    if col_match:
        cols = [c.strip() for c in col_match.group(1).split(",")]
        # Remove trailing VALUES if present (clickhouse-driver style)
        query = re.sub(r'\bVALUES\s*$', '', query, flags=re.IGNORECASE).strip()
    elif rows:
        cols = list(rows[0].keys())
        tbl_match = re.search(r'INSERT\s+INTO\s+(\w+)', query, re.IGNORECASE)
        tbl  = tbl_match.group(1) if tbl_match else "unknown"
        query = f"INSERT INTO {tbl} ({', '.join(cols)})"
    else:
        return query, []

    placeholders = ", ".join(["?" for _ in cols])
    dml = f"{query} VALUES ({placeholders})"

    row_values = [
        [_adapt(row.get(c)) for c in cols]
        for row in rows
    ]
    return dml, row_values


# ════════════════════════════════════════════════════════════════════════════
# Lifecycle
# ════════════════════════════════════════════════════════════════════════════

def init_duckdb(path: str | Path | None = None) -> None:
    """
    Initialise the DuckDB database (synchronous — call from async lifespan
    via ``await asyncio.to_thread(init_duckdb)`` or directly since it is
    fast).

    Creates the file and runs the DDL for both history tables.  Safe to
    call on an existing database — all DDL is idempotent.
    """
    global _duck_conn, _duck_path, _duck_available
    import duckdb

    raw = path or os.environ.get("DUCKDB_PATH") or _DEFAULT_PATH
    _duck_path = Path(raw)
    _duck_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        with _duck_lock:
            _duck_conn = duckdb.connect(str(_duck_path))
            for stmt in _DDL_STATEMENTS:
                _duck_conn.execute(stmt.strip())
        _duck_available = True
        logger.info("DuckDB database ready at %s", _duck_path)
    except Exception as exc:
        _duck_available = False
        logger.error("DuckDB initialisation failed: %s", exc)
        raise


def close_duckdb() -> None:
    """Close the global DuckDB connection."""
    global _duck_conn
    with _duck_lock:
        if _duck_conn is not None:
            _duck_conn.close()
            _duck_conn = None
    logger.info("DuckDB connection closed")


# ════════════════════════════════════════════════════════════════════════════
# Public async API  (mirrors db.clickhouse.ch_execute / ch_query)
# ════════════════════════════════════════════════════════════════════════════

async def duck_execute(query: str, params: Any = None) -> None:
    """
    Execute a DuckDB INSERT / DDL statement asynchronously.

    ``params`` may be:
    - A list of dicts (ClickHouse bulk-insert style)
    - A dict of named params (unused for INSERT, kept for symmetry)
    - ``None``
    """
    def _run() -> None:
        with _duck_lock:
            if _duck_conn is None:
                raise RuntimeError("DuckDB connection is not open")

            if isinstance(params, list) and params and isinstance(params[0], dict):
                # ClickHouse-style: INSERT … VALUES followed by list-of-dicts
                dml, row_values = _build_insert(query, params)
                for vals in row_values:
                    _duck_conn.execute(dml, vals)
            else:
                q, values = _translate_select(query, params or {})
                _duck_conn.execute(q, values)

    await asyncio.to_thread(_run)


async def duck_query(query: str, params: Any = None) -> list[dict]:
    """
    Execute a DuckDB SELECT and return rows as a list of dicts.

    Automatically wraps queries on history tables in a ROW_NUMBER()
    deduplication CTE to replicate ClickHouse ``ReplacingMergeTree``
    semantics (latest row per key wins).
    """
    def _run() -> list[dict]:
        with _duck_lock:
            if _duck_conn is None:
                raise RuntimeError("DuckDB connection is not open")

            q, values = _translate_select(query, params or {})

            # Apply dedup wrapper for history tables
            table = _detect_table(q)
            if table:
                q = _wrap_dedup(q, table)

            rel = _duck_conn.execute(q, values)
            cols = [desc[0] for desc in rel.description]
            return [dict(zip(cols, row)) for row in rel.fetchall()]

    return await asyncio.to_thread(_run)

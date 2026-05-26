"""
SQLite backend — automatic fallback for PostgreSQL when offline / unconfigured.

Uses ``aiosqlite`` for fully async access.  Provides a ``LocalConnection``
wrapper that mimics the asyncpg Connection interface used by the routers
(fetchrow / fetch / fetchval / execute / executemany / transaction), so
routers need no changes beyond their import statements.

Startup
-------
Call ``await init_sqlite()`` once from the app lifespan.  The DDL is
idempotent (CREATE TABLE / VIEW IF NOT EXISTS), so it is safe to re-run.

Per-request usage
-----------------
Use ``get_conn()`` as a FastAPI dependency — it opens a fresh aiosqlite
connection for each request and closes it on exit.  WAL journal mode
allows concurrent reads with serialised writes, which is adequate for a
local desktop app.

Stored-function equivalents
---------------------------
PostgreSQL stores three helper functions (fn_save_bond_position,
fn_bulk_load_positions, fn_save_curve_snapshot).  ``LocalConnection``
detects calls to these functions and delegates to Python implementations
so the router SQL strings require no translation.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

import aiosqlite
from fastapi import HTTPException

from db.errors import UniqueViolationError

logger = logging.getLogger(__name__)

# ── Database file path (overrideable via env var) ────────────────────────────
_DEFAULT_PATH = Path("qlgui_local.db")
_sqlite_path: Path | None = None     # set by init_sqlite()


# ════════════════════════════════════════════════════════════════════════════
# DDL — run once at startup
# ════════════════════════════════════════════════════════════════════════════

_DDL = """\
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS bond_definitions (
    bond_id                  INTEGER PRIMARY KEY,
    bond_type                TEXT    NOT NULL CHECK(bond_type IN ('fixed','zero','tips')),
    label                    TEXT,
    cusip                    TEXT,
    isin                     TEXT,
    ticker                   TEXT,
    issue_date               TEXT    NOT NULL,
    maturity_date            TEXT    NOT NULL,
    face_amount              REAL    NOT NULL DEFAULT 100.0,
    redemption               REAL    NOT NULL DEFAULT 100.0,
    settlement_days          INTEGER NOT NULL DEFAULT 2,
    calendar                 TEXT    NOT NULL DEFAULT 'TARGET',
    coupon_rate              REAL,
    frequency                TEXT,
    day_count                TEXT,
    business_day_convention  TEXT,
    real_coupon_rate         REAL,
    base_cpi                 REAL,
    observation_lag_months   INTEGER,
    is_active                INTEGER NOT NULL DEFAULT 1,
    notes                    TEXT,
    created_at               TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now')),
    updated_at               TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now')),
    CONSTRAINT chk_bond_dates  CHECK (maturity_date > issue_date)
);

CREATE INDEX IF NOT EXISTS ix_bond_def_isin   ON bond_definitions(isin)  WHERE isin  IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_bond_def_cusip  ON bond_definitions(cusip) WHERE cusip IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_bond_isin
    ON bond_definitions(isin)  WHERE isin  IS NOT NULL AND is_active = 1;
CREATE UNIQUE INDEX IF NOT EXISTS uq_bond_cusip
    ON bond_definitions(cusip) WHERE cusip IS NOT NULL AND is_active = 1;

CREATE TABLE IF NOT EXISTS bond_positions (
    position_id                  INTEGER PRIMARY KEY,
    bond_id                      INTEGER NOT NULL REFERENCES bond_definitions(bond_id),
    portfolio_name               TEXT    NOT NULL DEFAULT 'default',
    position_date                TEXT    NOT NULL DEFAULT (date('now')),
    quantity                     REAL    NOT NULL,
    pricing_mode                 TEXT    NOT NULL DEFAULT 'rate'
                                 CHECK(pricing_mode IN ('rate','market')),
    flat_rate                    REAL,
    purchase_date                TEXT,
    purchase_clean_price         REAL,
    purchase_real_clean_price    REAL,
    purchase_inflation_factor    REAL,
    current_cpi                  REAL,
    flat_inflation_rate          REAL,
    real_discount_rate           REAL,
    notes                        TEXT,
    created_at                   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now')),
    updated_at                   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now'))
);

CREATE INDEX IF NOT EXISTS ix_bond_pos_bond      ON bond_positions(bond_id);
CREATE INDEX IF NOT EXISTS ix_bond_pos_portfolio ON bond_positions(portfolio_name);
CREATE INDEX IF NOT EXISTS ix_bond_pos_date      ON bond_positions(position_date);

CREATE TABLE IF NOT EXISTS curve_definitions (
    curve_id     INTEGER PRIMARY KEY,
    curve_name   TEXT    NOT NULL,
    curve_type   TEXT    NOT NULL CHECK(curve_type IN ('bootstrap','fit')),
    description  TEXT,
    is_active    INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now')),
    updated_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now'))
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_curve_name
    ON curve_definitions(curve_name) WHERE is_active = 1;

CREATE TABLE IF NOT EXISTS curve_quotes (
    quote_id         INTEGER PRIMARY KEY,
    curve_id         INTEGER NOT NULL REFERENCES curve_definitions(curve_id) ON DELETE CASCADE,
    instrument_type  TEXT    NOT NULL CHECK(instrument_type IN ('deposit','swap','bond')),
    quote_date       TEXT    NOT NULL DEFAULT (date('now')),
    term             TEXT,
    rate             REAL,
    maturity_date    TEXT,
    coupon_rate      REAL,
    price            REAL,
    frequency        TEXT,
    is_active        INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now'))
);

CREATE INDEX IF NOT EXISTS ix_curve_quotes_curve ON curve_quotes(curve_id);
CREATE INDEX IF NOT EXISTS ix_curve_quotes_date  ON curve_quotes(quote_date);

CREATE TABLE IF NOT EXISTS curve_snapshots (
    snapshot_id      INTEGER PRIMARY KEY,
    curve_id         INTEGER NOT NULL REFERENCES curve_definitions(curve_id),
    reference_date   TEXT    NOT NULL,
    curve_type       TEXT    NOT NULL,
    interpolation    TEXT,
    fit_method       TEXT,
    fit_parameters   TEXT,        -- JSON stored as text (no native JSONB in SQLite)
    fit_iterations   INTEGER,
    created_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now'))
);

CREATE INDEX IF NOT EXISTS ix_snap_curve ON curve_snapshots(curve_id);
CREATE INDEX IF NOT EXISTS ix_snap_ref   ON curve_snapshots(reference_date);

CREATE TABLE IF NOT EXISTS curve_snapshot_points (
    point_id         INTEGER PRIMARY KEY,
    snapshot_id      INTEGER NOT NULL REFERENCES curve_snapshots(snapshot_id) ON DELETE CASCADE,
    tenor            TEXT    NOT NULL,
    target_date      TEXT    NOT NULL,
    years            REAL    NOT NULL,
    zero_rate        REAL    NOT NULL,
    discount_factor  REAL    NOT NULL,
    forward_rate     REAL    NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_snap_pts_snap ON curve_snapshot_points(snapshot_id);

-- ── Views ─────────────────────────────────────────────────────────────────────

CREATE VIEW IF NOT EXISTS v_positions_detail AS
SELECT
    p.position_id,
    p.portfolio_name,
    p.position_date,
    p.quantity,
    p.pricing_mode,
    p.flat_rate,
    p.purchase_date,
    p.purchase_clean_price,
    p.purchase_real_clean_price,
    p.purchase_inflation_factor,
    p.current_cpi,
    p.flat_inflation_rate,
    p.real_discount_rate,
    p.notes             AS position_notes,
    p.created_at,
    p.updated_at,
    b.bond_id,
    b.bond_type,
    b.label,
    b.cusip,
    b.isin,
    b.ticker,
    b.issue_date,
    b.maturity_date,
    b.face_amount,
    b.redemption,
    b.settlement_days,
    b.calendar,
    b.coupon_rate,
    b.frequency,
    b.day_count,
    b.business_day_convention,
    b.real_coupon_rate,
    b.base_cpi,
    b.observation_lag_months,
    b.notes             AS bond_notes
FROM bond_positions p
JOIN bond_definitions b ON b.bond_id = p.bond_id
WHERE b.is_active = 1;

-- SQLite does not support DISTINCT ON; use a correlated subquery instead.
CREATE VIEW IF NOT EXISTS v_curve_latest_snapshot AS
SELECT
    s.snapshot_id,
    s.curve_id,
    d.curve_name,
    d.curve_type    AS definition_type,
    s.reference_date,
    s.curve_type    AS snapshot_type,
    s.interpolation,
    s.fit_method,
    s.fit_parameters,
    s.fit_iterations,
    s.created_at
FROM curve_snapshots s
JOIN curve_definitions d ON d.curve_id = s.curve_id
WHERE s.snapshot_id = (
    SELECT snapshot_id FROM curve_snapshots cs
    WHERE cs.curve_id = s.curve_id
    ORDER BY cs.created_at DESC
    LIMIT 1
);
"""


# ════════════════════════════════════════════════════════════════════════════
# SQL translation helpers
# ════════════════════════════════════════════════════════════════════════════

def _pg_to_sqlite(sql: str) -> str:
    """
    Translate a PostgreSQL-flavoured query to SQLite-compatible SQL.

    Transformations applied (in order):
    1. Strip ``quant.`` schema prefix from all identifiers.
    2. Strip PostgreSQL type casts from placeholders (``$1::jsonb`` → ``?``).
    3. Replace remaining ``$N`` positional placeholders with ``?``.
    4. Normalise ``is_active`` boolean: ``AND is_active`` → ``AND is_active = 1``
       (PostgreSQL allows bare boolean columns in WHERE; SQLite requires = 1).
    """
    sql = sql.replace("quant.", "")
    sql = re.sub(r'\$\d+::\w+(?:\[\])?', '?', sql)   # $1::jsonb, $2::text[], …
    sql = re.sub(r'\$\d+', '?', sql)
    # Fix bare boolean column references in WHERE / AND / OR clauses
    sql = re.sub(r'\bAND\s+is_active\b(?!\s*[=!<>])', 'AND is_active = 1', sql)
    sql = re.sub(r'\bWHERE\s+is_active\b(?!\s*[=!<>])', 'WHERE is_active = 1', sql)
    return sql


def _adapt(v: Any) -> Any:
    """Convert Python types that SQLite cannot handle natively."""
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, bool):
        return 1 if v else 0
    return v


def _adapt_row(args: tuple | list) -> tuple:
    return tuple(_adapt(a) for a in args)


# ════════════════════════════════════════════════════════════════════════════
# Transaction context manager
# ════════════════════════════════════════════════════════════════════════════

class _SQLiteTransaction:
    """
    Async context manager that wraps an explicit SQLite BEGIN / COMMIT / ROLLBACK.
    Returned by ``LocalConnection.transaction()`` to mirror asyncpg's interface.
    """

    def __init__(self, raw_conn: aiosqlite.Connection) -> None:
        self._conn = raw_conn

    async def __aenter__(self) -> "_SQLiteTransaction":
        await self._conn.execute("BEGIN IMMEDIATE")
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> bool:
        if exc_type is None:
            await self._conn.execute("COMMIT")
        else:
            await self._conn.execute("ROLLBACK")
        return False   # do not suppress exceptions


# ════════════════════════════════════════════════════════════════════════════
# LocalConnection — asyncpg-compatible wrapper around aiosqlite
# ════════════════════════════════════════════════════════════════════════════

class LocalConnection:
    """
    Wraps one ``aiosqlite.Connection`` and exposes the subset of the asyncpg
    ``Connection`` API that the QuantLib-GUI routers actually use.

    Method signatures match asyncpg exactly so routers can type-hint ``Any``
    and remain forward-compatible with either backend.
    """

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn

    # ── Core query methods ────────────────────────────────────────────────

    async def fetchrow(self, sql: str, *args) -> dict | None:
        """Execute *sql* and return the first row as a dict, or None."""
        # Intercept stored-function calls before any SQL translation
        if "fn_save_bond_position" in sql:
            bond_data = json.loads(args[0])
            pos_data  = json.loads(args[1])
            return await self._save_bond_position(bond_data, pos_data)
        if "fn_save_curve_snapshot" in sql:
            snap_id = await self._save_curve_snapshot(*args)
            return {"snapshot_id": snap_id}

        sql = _pg_to_sqlite(sql)
        async with self._conn.execute(sql, _adapt_row(args)) as cur:
            row = await cur.fetchone()
            if row is None:
                return None
            cols = [d[0] for d in cur.description]
            return dict(zip(cols, row))

    async def fetch(self, sql: str, *args) -> list[dict]:
        """Execute *sql* and return all rows as a list of dicts."""
        if "fn_bulk_load_positions" in sql:
            payload = json.loads(args[0])
            return await self._bulk_load_positions(payload)

        sql = _pg_to_sqlite(sql)
        async with self._conn.execute(sql, _adapt_row(args)) as cur:
            rows = await cur.fetchall()
            if not rows:
                return []
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in rows]

    async def fetchval(self, sql: str, *args) -> Any:
        """Execute *sql* and return the first column of the first row."""
        if "fn_save_curve_snapshot" in sql:
            return await self._save_curve_snapshot(*args)

        sql = _pg_to_sqlite(sql)
        async with self._conn.execute(sql, _adapt_row(args)) as cur:
            row = await cur.fetchone()
            return row[0] if row else None

    async def execute(self, sql: str, *args) -> str:
        """
        Execute a DML statement and return an asyncpg-style status tag
        (e.g. ``"DELETE 1"``, ``"UPDATE 0"``).

        Raises ``UniqueViolationError`` on UNIQUE constraint failures.
        """
        command = sql.strip().split()[0].upper()
        sql = _pg_to_sqlite(sql)
        try:
            cur = await self._conn.execute(sql, _adapt_row(args))
            return f"{command} {cur.rowcount}"
        except sqlite3.IntegrityError as exc:
            if "UNIQUE" in str(exc).upper():
                raise UniqueViolationError(str(exc)) from exc
            raise

    async def executemany(self, sql: str, args_seq) -> None:
        """Execute *sql* for each row in *args_seq*."""
        sql = _pg_to_sqlite(sql)
        converted = [_adapt_row(row) for row in args_seq]
        try:
            await self._conn.executemany(sql, converted)
        except sqlite3.IntegrityError as exc:
            if "UNIQUE" in str(exc).upper():
                raise UniqueViolationError(str(exc)) from exc
            raise

    def transaction(self) -> _SQLiteTransaction:
        """Return a context manager for an explicit BEGIN / COMMIT / ROLLBACK."""
        return _SQLiteTransaction(self._conn)

    # ── Stored-function Python equivalents ───────────────────────────────

    async def _save_bond_position(self, bond: dict, pos: dict) -> dict:
        """
        Python equivalent of ``quant.fn_save_bond_position``.

        Atomically:
          1. Look up an existing active bond_definition by ISIN or CUSIP.
          2. If none found, insert a new bond_definition.
          3. Insert a bond_position referencing it.

        Uses SAVEPOINT for atomicity so this can be called both inside and
        outside an explicit transaction.
        """
        def _s(v):  # strip whitespace; return None for empty strings
            return str(v).strip() or None if v is not None else None

        isin  = _s(bond.get("isin"))
        cusip = _s(bond.get("cusip"))

        sp = "sp_savebond"
        await self._conn.execute(f"SAVEPOINT {sp}")
        try:
            # 1. Find existing bond
            bond_id = None
            if isin:
                async with self._conn.execute(
                    "SELECT bond_id FROM bond_definitions "
                    "WHERE isin = ? AND is_active = 1 LIMIT 1",
                    (isin,),
                ) as cur:
                    row = await cur.fetchone()
                    if row:
                        bond_id = row[0]

            if bond_id is None and cusip:
                async with self._conn.execute(
                    "SELECT bond_id FROM bond_definitions "
                    "WHERE cusip = ? AND is_active = 1 LIMIT 1",
                    (cusip,),
                ) as cur:
                    row = await cur.fetchone()
                    if row:
                        bond_id = row[0]

            # 2. Insert bond if not found
            if bond_id is None:
                cur = await self._conn.execute(
                    """
                    INSERT INTO bond_definitions (
                        bond_type, label, cusip, isin, ticker,
                        issue_date, maturity_date, face_amount, redemption,
                        settlement_days, calendar,
                        coupon_rate, frequency, day_count, business_day_convention,
                        real_coupon_rate, base_cpi, observation_lag_months, notes
                    ) VALUES (?,?,?,?,?, ?,?,?,?,?,?, ?,?,?,?, ?,?,?,?)
                    """,
                    (
                        bond["bond_type"],
                        _s(bond.get("label")),
                        _s(bond.get("cusip")),
                        _s(bond.get("isin")),
                        _s(bond.get("ticker")),
                        bond.get("issue_date"),
                        bond.get("maturity_date") or bond.get("maturity"),
                        float(bond.get("face_amount") or 100),
                        float(bond.get("redemption") or 100),
                        int(bond.get("settlement_days") or 2),
                        bond.get("calendar") or "TARGET",
                        bond.get("coupon_rate"),
                        _s(bond.get("frequency")),
                        _s(bond.get("day_count")),
                        _s(bond.get("business_day_convention")),
                        bond.get("real_coupon_rate"),
                        bond.get("base_cpi"),
                        bond.get("observation_lag_months"),
                        _s(bond.get("notes")),
                    ),
                )
                bond_id = cur.lastrowid

            # 3. Insert position
            pos_date = pos.get("position_date") or date.today().isoformat()
            cur = await self._conn.execute(
                """
                INSERT INTO bond_positions (
                    bond_id, portfolio_name, position_date, quantity,
                    pricing_mode, flat_rate,
                    purchase_date, purchase_clean_price,
                    purchase_real_clean_price, purchase_inflation_factor,
                    current_cpi, flat_inflation_rate, real_discount_rate, notes
                ) VALUES (?,?,?,?, ?,?, ?,?,?,?, ?,?,?,?)
                """,
                (
                    bond_id,
                    pos.get("portfolio_name") or "default",
                    pos_date,
                    float(pos["quantity"]),
                    pos.get("pricing_mode") or "rate",
                    pos.get("flat_rate"),
                    pos.get("purchase_date"),
                    pos.get("purchase_clean_price"),
                    pos.get("purchase_real_clean_price"),
                    pos.get("purchase_inflation_factor"),
                    pos.get("current_cpi"),
                    pos.get("flat_inflation_rate"),
                    pos.get("real_discount_rate"),
                    _s(pos.get("notes")),
                ),
            )
            position_id = cur.lastrowid

            await self._conn.execute(f"RELEASE {sp}")
            return {"out_bond_id": bond_id, "out_position_id": position_id}

        except Exception:
            await self._conn.execute(f"ROLLBACK TO {sp}")
            await self._conn.execute(f"RELEASE {sp}")
            raise

    async def _bulk_load_positions(self, payload: list[dict]) -> list[dict]:
        """
        Python equivalent of ``quant.fn_bulk_load_positions``.

        Processes each ``{bond: …, position: …}`` item independently;
        a per-row failure does not abort the batch.
        """
        results: list[dict] = []
        for i, item in enumerate(payload, start=1):
            try:
                row = await self._save_bond_position(item["bond"], item["position"])
                results.append({
                    "row_num":         i,
                    "out_bond_id":     row["out_bond_id"],
                    "out_position_id": row["out_position_id"],
                    "err":             None,
                })
            except Exception as exc:
                results.append({
                    "row_num":         i,
                    "out_bond_id":     None,
                    "out_position_id": None,
                    "err":             str(exc),
                })
        return results

    async def _save_curve_snapshot(self, *args) -> int:
        """
        Python equivalent of ``quant.fn_save_curve_snapshot``.

        Positional args match the router call::

            curve_id, ref_date, curve_type, interpolation,
            fit_method, fit_parameters_json, fit_iterations, points_json
        """
        (curve_id, ref_date, curve_type, interpolation,
         fit_method, fit_params_json, fit_iterations, points_json) = args

        # fit_parameters_json may already be a string or None
        if isinstance(fit_params_json, dict):
            fit_params_json = json.dumps(fit_params_json)

        sp = "sp_snap"
        await self._conn.execute(f"SAVEPOINT {sp}")
        try:
            cur = await self._conn.execute(
                """
                INSERT INTO curve_snapshots (
                    curve_id, reference_date, curve_type,
                    interpolation, fit_method, fit_parameters, fit_iterations
                ) VALUES (?,?,?,?,?,?,?)
                """,
                (curve_id, ref_date, curve_type,
                 interpolation, fit_method, fit_params_json, fit_iterations),
            )
            snapshot_id = cur.lastrowid

            points: list[dict] = (
                json.loads(points_json)
                if isinstance(points_json, str)
                else (points_json or [])
            )
            for pt in points:
                await self._conn.execute(
                    """
                    INSERT INTO curve_snapshot_points (
                        snapshot_id, tenor, target_date, years,
                        zero_rate, discount_factor, forward_rate
                    ) VALUES (?,?,?,?,?,?,?)
                    """,
                    (
                        snapshot_id,
                        pt.get("tenor"),
                        pt.get("date"),          # API field is "date", column is target_date
                        float(pt.get("years", 0)),
                        float(pt.get("zero_rate", 0)),
                        float(pt.get("discount_factor", 0)),
                        float(pt.get("forward_rate", 0)),
                    ),
                )

            await self._conn.execute(f"RELEASE {sp}")
            return snapshot_id

        except Exception:
            await self._conn.execute(f"ROLLBACK TO {sp}")
            await self._conn.execute(f"RELEASE {sp}")
            raise


# ════════════════════════════════════════════════════════════════════════════
# Lifecycle
# ════════════════════════════════════════════════════════════════════════════

async def init_sqlite(path: str | Path | None = None) -> None:
    """
    Initialise the SQLite database.

    Creates the file (and any parent directories) if necessary, then
    runs the DDL to create tables and views.  Safe to call on a database
    that already contains data — all DDL is idempotent.
    """
    global _sqlite_path
    raw = path or os.environ.get("SQLITE_PATH") or _DEFAULT_PATH
    _sqlite_path = Path(raw)
    _sqlite_path.parent.mkdir(parents=True, exist_ok=True)

    async with aiosqlite.connect(str(_sqlite_path)) as setup:
        # executescript is synchronous in sqlite3; run it in the aiosqlite thread
        await setup.executescript(_DDL)
        await setup.commit()

    logger.info("SQLite database ready at %s", _sqlite_path)


# ── FastAPI dependency ───────────────────────────────────────────────────────

async def get_conn():
    """
    FastAPI dependency — yields a ``LocalConnection`` (asyncpg-compatible)
    backed by a fresh aiosqlite connection.  The connection is closed when
    the request finishes.
    """
    if _sqlite_path is None:
        raise HTTPException(
            status_code=503,
            detail="SQLite backend is not initialised.",
        )
    async with aiosqlite.connect(
        str(_sqlite_path), isolation_level=None   # manual transaction mode
    ) as raw:
        await raw.execute("PRAGMA journal_mode=WAL")
        await raw.execute("PRAGMA foreign_keys=ON")
        yield LocalConnection(raw)

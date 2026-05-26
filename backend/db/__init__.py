"""
Unified database interface — OLTP (bond/curve master data) + OLAP (price history).

Backend selection
-----------------
At startup ``init_backends()`` probes the configured servers:

  OLTP preference order:  PostgreSQL → SQLite (local file)
  OLAP preference order:  ClickHouse → DuckDB (local file)

If a primary backend is unreachable, the corresponding fallback is
initialised automatically.  Routers import ``get_conn``, ``ch_execute``,
and ``ch_query`` from this module — they always get the active backend.

Health
------
``backend_status()`` returns a dict describing which backends are live;
``main.py`` exposes this through the ``/api/health`` endpoint.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException

logger = logging.getLogger(__name__)

# ── Active-backend registry ───────────────────────────────────────────────
# Values: "postgres" | "sqlite" | "none"
#         "clickhouse" | "duckdb" | "none"
_oltp_backend: str = "none"
_olap_backend: str = "none"


# ════════════════════════════════════════════════════════════════════════════
# Startup / shutdown
# ════════════════════════════════════════════════════════════════════════════

async def init_backends() -> None:
    """
    Probe each backend in preference order and activate the first that
    connects successfully.  Logs the outcome at INFO level.
    """
    global _oltp_backend, _olap_backend

    # ── OLTP: PostgreSQL → SQLite ─────────────────────────────────────────
    try:
        from db.postgres import init_pool, _unavailable as _pg_unavail
        await init_pool()
        # Re-read the flag after init_pool sets it
        from db.postgres import _unavailable as pg_fail
        if not pg_fail:
            _oltp_backend = "postgres"
            logger.info("OLTP backend: PostgreSQL")
    except Exception as exc:
        logger.warning("PostgreSQL probe failed (%s) — trying SQLite", exc)

    if _oltp_backend == "none":
        try:
            from db.sqlite_store import init_sqlite
            await init_sqlite()
            _oltp_backend = "sqlite"
            logger.info("OLTP backend: SQLite (offline fallback)")
        except Exception as exc:
            logger.error("SQLite init failed: %s — OLTP unavailable", exc)

    # ── OLAP: ClickHouse → DuckDB ────────────────────────────────────────
    try:
        from db import clickhouse as _ch
        _ch.check_availability()
        if _ch._ch_available:
            _olap_backend = "clickhouse"
            logger.info("OLAP backend: ClickHouse")
    except Exception as exc:
        logger.warning("ClickHouse probe failed (%s) — trying DuckDB", exc)

    if _olap_backend == "none":
        try:
            from db.duckdb_store import init_duckdb
            await __import__("asyncio").to_thread(init_duckdb)
            _olap_backend = "duckdb"
            logger.info("OLAP backend: DuckDB (offline fallback)")
        except Exception as exc:
            logger.error("DuckDB init failed: %s — OLAP unavailable", exc)


async def close_backends() -> None:
    """Close all active backend connections at shutdown."""
    if _oltp_backend == "postgres":
        from db.postgres import close_pool
        await close_pool()

    if _olap_backend == "duckdb":
        from db.duckdb_store import close_duckdb
        close_duckdb()


def backend_status() -> dict:
    """Return a summary of which backends are active."""
    return {"oltp": _oltp_backend, "olap": _olap_backend}


# ════════════════════════════════════════════════════════════════════════════
# Unified FastAPI dependency — OLTP connection
# ════════════════════════════════════════════════════════════════════════════

async def get_conn():
    """
    FastAPI dependency that yields a database connection from the active
    OLTP backend.

    Yields an ``asyncpg.Connection`` when PostgreSQL is active, or a
    ``LocalConnection`` (asyncpg-compatible wrapper) when SQLite is active.
    Routers should type-hint the parameter as ``Any``.
    """
    if _oltp_backend == "postgres":
        from db.postgres import _pool, _unavailable
        if _unavailable or _pool is None:
            raise HTTPException(
                status_code=503,
                detail="PostgreSQL is not available.",
            )
        async with _pool.acquire() as conn:
            yield conn

    elif _oltp_backend == "sqlite":
        from db.sqlite_store import get_conn as _sq_get
        async for conn in _sq_get():
            yield conn

    else:
        raise HTTPException(
            status_code=503,
            detail="No OLTP database backend is available. "
                   "Configure PostgreSQL or allow SQLite fallback.",
        )


# ════════════════════════════════════════════════════════════════════════════
# Unified OLAP helpers — mirrors db.clickhouse interface
# ════════════════════════════════════════════════════════════════════════════

async def ch_execute(query: str, params: Any = None) -> None:
    """
    Execute an INSERT / DDL against the active OLAP backend.

    Delegates to ClickHouse or DuckDB transparently.
    Silently no-ops when both backends are unavailable (price-history
    persistence is best-effort and must not abort pricing responses).
    """
    if _olap_backend == "clickhouse":
        from db.clickhouse import ch_execute as _ch_ex
        await _ch_ex(query, params)
    elif _olap_backend == "duckdb":
        from db.duckdb_store import duck_execute as _dk_ex
        await _dk_ex(query, params)
    else:
        logger.debug("ch_execute: no OLAP backend — skipping persist")


async def ch_query(query: str, params: Any = None) -> list[dict]:
    """
    Execute a SELECT against the active OLAP backend and return rows as
    a list of dicts.

    Raises HTTP 503 when both backends are unavailable.
    """
    if _olap_backend == "clickhouse":
        from db.clickhouse import ch_query as _ch_q
        return await _ch_q(query, params)
    elif _olap_backend == "duckdb":
        from db.duckdb_store import duck_query as _dk_q
        return await _dk_q(query, params)
    else:
        raise HTTPException(
            status_code=503,
            detail="No OLAP database backend is available. "
                   "Configure ClickHouse or allow DuckDB fallback.",
        )

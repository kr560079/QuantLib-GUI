"""
ClickHouse client — clickhouse-driver (sync).

The sync driver is called from async FastAPI endpoints via
``asyncio.to_thread``, which runs it in a thread pool so the event
loop is never blocked.

Usage in a FastAPI endpoint::

    from db.clickhouse import ch_execute, ch_query

    @router.post("/save")
    async def save(data: MyModel):
        await ch_execute(
            "INSERT INTO quant.bond_price_history VALUES",
            [{"price_date": ..., "bond_id": ...}]
        )
"""

from __future__ import annotations
import asyncio
import os
import logging
from typing import Any
from fastapi import HTTPException

logger = logging.getLogger(__name__)

_ch_available: bool | None = None   # None = not yet tested


def _dsn_kwargs() -> dict:
    return dict(
        host=os.environ.get("CH_HOST", "localhost"),
        port=int(os.environ.get("CH_PORT", 9000)),
        database=os.environ.get("CH_DATABASE", "quant"),
        user=os.environ.get("CH_USER", "quant_app"),
        password=os.environ.get("CH_PASSWORD", ""),
        connect_timeout=10,
        send_receive_timeout=60,
    )


def _get_client():
    """Return a fresh clickhouse-driver Client.  Lightweight — not pooled."""
    from clickhouse_driver import Client  # lazy import
    return Client(**_dsn_kwargs())


def check_availability() -> None:
    """Probe ClickHouse and set _ch_available.  Called at startup."""
    global _ch_available
    try:
        c = _get_client()
        c.execute("SELECT 1")
        _ch_available = True
        logger.info("ClickHouse available at %s/%s",
                    os.environ.get("CH_HOST"), os.environ.get("CH_DATABASE"))
    except Exception as exc:
        _ch_available = False
        logger.warning("ClickHouse unavailable: %s — price-history endpoints will return 503", exc)


def _require_available() -> None:
    if _ch_available is False:
        raise HTTPException(
            status_code=503,
            detail="ClickHouse is not available. Check credentials and connectivity.",
        )


# ── Async wrappers ────────────────────────────────────────────

async def ch_execute(query: str, params: Any = None) -> None:
    """
    Run a ClickHouse INSERT / DDL statement asynchronously.
    ``params`` is typically a list-of-dicts for INSERT … VALUES.
    """
    _require_available()

    def _run():
        c = _get_client()
        if params is not None:
            c.execute(query, params)
        else:
            c.execute(query)

    await asyncio.to_thread(_run)


async def ch_query(query: str, params: Any = None) -> list[dict]:
    """
    Run a ClickHouse SELECT and return rows as a list of dicts.
    """
    _require_available()

    def _run():
        c = _get_client()
        rows, cols_meta = c.execute(
            query, params or {}, with_column_types=True
        )
        col_names = [col[0] for col in cols_meta]
        return [dict(zip(col_names, row)) for row in rows]

    return await asyncio.to_thread(_run)

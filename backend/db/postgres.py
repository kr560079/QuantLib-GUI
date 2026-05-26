"""
PostgreSQL connection pool — asyncpg.

Credentials are read from environment variables (loaded from backend/.env
by main.py at startup).  The pool is created lazily on first use and
closed cleanly on app shutdown.

Usage in a FastAPI endpoint::

    from db.postgres import get_conn

    @router.get("/foo")
    async def foo(conn = Depends(get_conn)):
        rows = await conn.fetch("SELECT ...")
        return [dict(r) for r in rows]
"""

from __future__ import annotations
import os
import logging
import asyncpg
from fastapi import HTTPException

logger = logging.getLogger(__name__)

_pool: asyncpg.Pool | None = None
_unavailable: bool = False   # True when connection failed at startup


# ── Pool lifecycle ────────────────────────────────────────────

async def init_pool() -> None:
    """Create the connection pool.  Called from app lifespan startup."""
    global _pool, _unavailable
    dsn_params = dict(
        host=os.environ.get("PG_HOST", "localhost"),
        port=int(os.environ.get("PG_PORT", 5432)),
        database=os.environ.get("PG_DATABASE", "qlgui"),
        user=os.environ.get("PG_USER", "quant_ui"),
        password=os.environ.get("PG_PASSWORD", ""),
        min_size=1,
        max_size=5,
        command_timeout=30,
        server_settings={"search_path": "quant,public"},
    )
    try:
        _pool = await asyncpg.create_pool(**dsn_params)
        logger.info("PostgreSQL pool created (%s@%s/%s)",
                    dsn_params["user"], dsn_params["host"], dsn_params["database"])
    except Exception as exc:
        _unavailable = True
        logger.warning("PostgreSQL unavailable: %s — DB endpoints will return 503", exc)


async def close_pool() -> None:
    """Close the connection pool.  Called from app lifespan shutdown."""
    global _pool
    if _pool:
        await _pool.close()
        _pool = None
        logger.info("PostgreSQL pool closed")


# ── FastAPI dependency ────────────────────────────────────────

async def get_conn():
    """
    FastAPI dependency — yields an asyncpg connection from the pool.
    Raises HTTP 503 if the pool was never created (DB unreachable at startup).
    """
    if _unavailable or _pool is None:
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL is not available. Check DB credentials and connectivity.",
        )
    async with _pool.acquire() as conn:
        yield conn

"""
QuantLib GUI — FastAPI backend entry point.
Spawned by Electron main process; port injected via BACKEND_PORT env var.

Credentials are read from backend/.env (gitignored).
Database connections are established at startup and closed at shutdown.
Both PostgreSQL and ClickHouse are optional: if unreachable, their endpoints
return HTTP 503 instead of crashing the app.
"""

import os
import logging
from contextlib import asynccontextmanager

# Load .env from the same directory as this file (before importing db modules)
from pathlib import Path
env_path = Path(__file__).parent / ".env"
if env_path.exists():
    from dotenv import load_dotenv
    load_dotenv(env_path)

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from routers import bonds, curves
from routers.positions import router as positions_router
from routers.curve_data import router as curve_data_router
from routers.price_history import router as price_history_router

from db.postgres import init_pool, close_pool
from db import clickhouse as ch

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown lifecycle."""
    # ── Startup ──────────────────────────────────────────────
    await init_pool()          # PostgreSQL pool (logs warning if unavailable)
    ch.check_availability()    # ClickHouse probe (logs warning if unavailable)
    yield
    # ── Shutdown ─────────────────────────────────────────────
    await close_pool()


app = FastAPI(
    title="QuantLib GUI API",
    version="0.2.0",
    lifespan=lifespan,
)

# Allow all origins — server only listens on localhost
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Calculation routers (stateless, no DB) ────────────────────
app.include_router(bonds.router,  prefix="/api/bonds",  tags=["bonds"])
app.include_router(curves.router, prefix="/api/curves", tags=["curves"])

# ── Persistence routers (require DB) ─────────────────────────
app.include_router(positions_router,    prefix="/api/positions",     tags=["positions"])
app.include_router(curve_data_router,   prefix="/api/curve-library", tags=["curve-library"])
app.include_router(price_history_router, prefix="/api/price-history", tags=["price-history"])


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "ql_version": _ql_version(),
        "pg": _pg_status(),
        "ch": _ch_status(),
    }


def _ql_version() -> str:
    try:
        import QuantLib as ql
        return ql.__version__
    except Exception as exc:
        return f"error: {exc}"


def _pg_status() -> str:
    from db.postgres import _pool, _unavailable
    if _unavailable:
        return "unavailable"
    return "connected" if _pool else "not initialised"


def _ch_status() -> str:
    from db.clickhouse import _ch_available
    if _ch_available is None:
        return "not checked"
    return "connected" if _ch_available else "unavailable"


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("BACKEND_PORT", 8765))
    uvicorn.run("main:app", host="127.0.0.1", port=port, reload=False)

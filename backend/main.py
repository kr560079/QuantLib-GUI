"""
QuantLib GUI — FastAPI backend entry point.
Spawned by Electron main process; port injected via BACKEND_PORT env var.
"""

import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from routers import bonds, curves

app = FastAPI(title="QuantLib GUI API", version="0.1.0")

# Allow all origins — this server only listens on localhost
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(bonds.router, prefix="/api/bonds", tags=["bonds"])
app.include_router(curves.router, prefix="/api/curves", tags=["curves"])


@app.get("/api/health")
def health():
    return {"status": "ok", "ql_version": _ql_version()}


def _ql_version() -> str:
    try:
        import QuantLib as ql
        return ql.__version__
    except Exception as exc:
        return f"error: {exc}"


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("BACKEND_PORT", 8765))
    uvicorn.run("main:app", host="127.0.0.1", port=port, reload=False)

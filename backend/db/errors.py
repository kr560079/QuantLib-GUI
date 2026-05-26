"""
Backend-agnostic database error types.

Import these in routers instead of backend-specific exception classes
so the router code stays decoupled from the active DB engine.
"""
from __future__ import annotations
import sqlite3

# ---------------------------------------------------------------------------
# Lazy asyncpg import — asyncpg may not be installed in offline-only setups
# ---------------------------------------------------------------------------
try:
    import asyncpg as _asyncpg
    _ASYNCPG_UNIQUE: type | None = _asyncpg.UniqueViolationError
except ImportError:
    _ASYNCPG_UNIQUE = None


class UniqueViolationError(Exception):
    """
    Raised by any backend when a UNIQUE constraint is violated.

    SQLite raises ``sqlite3.IntegrityError``; asyncpg raises
    ``asyncpg.UniqueViolationError``.  Both are caught in
    ``sqlite_store.LocalConnection`` / ``db.__init__.get_conn``
    and re-raised as this class so routers need only catch one type.
    """
    pass


def is_unique_violation(exc: BaseException) -> bool:
    """
    Return True if *exc* represents a unique-constraint violation from
    any supported backend (asyncpg, SQLite, or this module's own class).
    """
    if isinstance(exc, UniqueViolationError):
        return True
    # asyncpg (when postgres backend is active)
    if _ASYNCPG_UNIQUE is not None and isinstance(exc, _ASYNCPG_UNIQUE):
        return True
    # SQLite
    if isinstance(exc, sqlite3.IntegrityError) and "UNIQUE" in str(exc).upper():
        return True
    # Fallback: string inspection (catches any backend we missed)
    name = type(exc).__name__
    msg  = str(exc).upper()
    return "UNIQUEVIOLATION" in name.upper() or "UNIQUE CONSTRAINT" in msg

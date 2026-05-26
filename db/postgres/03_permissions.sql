-- ============================================================
-- 03_permissions.sql
-- Run in DBeaver connected as postgres (superuser) to qlgui
--
-- Grants the quant_app role the minimum permissions needed by
-- the FastAPI backend (quant_ui login user).
-- ============================================================

-- ── Schema usage ─────────────────────────────────────────────
GRANT USAGE ON SCHEMA quant TO quant_app;

-- ── Tables: SELECT ───────────────────────────────────────────
GRANT SELECT ON
    quant.bond_definitions,
    quant.bond_positions,
    quant.curve_definitions,
    quant.curve_quotes,
    quant.curve_snapshots,
    quant.curve_snapshot_points
TO quant_app;

-- ── Tables: INSERT ───────────────────────────────────────────
GRANT INSERT ON
    quant.bond_definitions,
    quant.bond_positions,
    quant.curve_definitions,
    quant.curve_quotes,
    quant.curve_snapshots,
    quant.curve_snapshot_points
TO quant_app;

-- ── Tables: UPDATE ───────────────────────────────────────────
GRANT UPDATE ON
    quant.bond_positions,
    quant.bond_definitions,
    quant.curve_definitions,
    quant.curve_quotes
TO quant_app;

-- ── Tables: DELETE ───────────────────────────────────────────
GRANT DELETE ON
    quant.bond_positions,
    quant.curve_quotes,
    quant.curve_snapshot_points
TO quant_app;

-- ── Sequences ────────────────────────────────────────────────
GRANT USAGE ON ALL SEQUENCES IN SCHEMA quant TO quant_app;

-- ── Views ────────────────────────────────────────────────────
GRANT SELECT ON
    quant.v_positions_detail,
    quant.v_curve_latest_snapshot
TO quant_app;

-- ── Functions ────────────────────────────────────────────────
-- Grant on all functions at once — avoids having to match exact
-- internal type names (INT vs INT4, etc.) for each signature.
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA quant TO quant_app;

-- ── Default privileges for future objects ────────────────────
-- "IN SCHEMA quant" omitted intentionally — PostgreSQL validates
-- the schema name at parse time, which can fail depending on
-- connection state.  Omitting it makes the policy apply globally
-- for quant_owner, which is fine since all objects are in quant.

ALTER DEFAULT PRIVILEGES FOR ROLE quant_owner
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO quant_app;

ALTER DEFAULT PRIVILEGES FOR ROLE quant_owner
    GRANT USAGE ON SEQUENCES TO quant_app;

-- ROUTINES = PG 14+  |  FUNCTIONS = PG 11-13
DO $$
BEGIN
    EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE quant_owner
                 GRANT EXECUTE ON ROUTINES TO quant_app';
EXCEPTION WHEN syntax_error THEN
    EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE quant_owner
                 GRANT EXECUTE ON FUNCTIONS TO quant_app';
END;
$$;

-- ============================================================
-- 01_roles.sql
-- Run as: psql -U postgres -f 01_roles.sql
--
-- Creates the qlgui database, the quant_owner role (DBO) and
-- the quant_app role (minimal app permissions), then two login
-- users that inherit those roles.
--
-- CHANGE the passwords before running on a real server.
--
-- Re-runnable: all role/user blocks use IF NOT EXISTS guards.
-- If qlgui already exists, the CREATE DATABASE line will print
-- an error — that is harmless, psql continues automatically.
-- ============================================================

-- ── Database ─────────────────────────────────────────────────
-- CREATE DATABASE cannot run inside a DO block.
-- Safe to run even if qlgui already exists (psql ignores the error
-- and continues to the \connect below).
CREATE DATABASE qlgui;

-- Connect to the application database for the rest of this script
\connect qlgui

-- ── Roles (no login — inherit permissions) ───────────────────

-- Schema owner / DBO: owns all objects, can do DDL
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'quant_owner') THEN
        CREATE ROLE quant_owner NOLOGIN;
    END IF;
END
$$;

-- Application role: minimal runtime permissions
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'quant_app') THEN
        CREATE ROLE quant_app NOLOGIN;
    END IF;
END
$$;

-- ── Login users ───────────────────────────────────────────────

-- DBA / schema owner login — change password!
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'quant_su') THEN
        CREATE ROLE quant_su LOGIN
            PASSWORD 'CHANGE_ME_su'
            IN ROLE quant_owner;
    END IF;
END
$$;

-- Application (UI) login — change password!
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'quant_ui') THEN
        CREATE ROLE quant_ui LOGIN
            PASSWORD 'CHANGE_ME_ui'
            IN ROLE quant_app;
    END IF;
END
$$;

-- ── Database-level grants ─────────────────────────────────────
GRANT CONNECT ON DATABASE qlgui TO quant_owner, quant_app;
GRANT CREATE  ON DATABASE qlgui TO quant_owner;

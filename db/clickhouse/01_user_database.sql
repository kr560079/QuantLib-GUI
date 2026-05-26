-- ============================================================
-- 01_user_database.sql
-- Run as: clickhouse-client --user default --multiquery < 01_user_database.sql
--
-- Creates the quant database and the quant_app user.
-- CHANGE the password before running.
-- ============================================================

-- Database
CREATE DATABASE IF NOT EXISTS quant;

-- Application user (change password!)
CREATE USER IF NOT EXISTS quant_app
    IDENTIFIED WITH sha256_password BY 'CHANGE_ME_ch'
    DEFAULT DATABASE quant;

-- Grant INSERT + SELECT on the quant database
GRANT INSERT, SELECT ON quant.* TO quant_app;

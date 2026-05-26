-- ============================================================
-- db/duckdb/01_schema.sql  — REFERENCE ONLY
--
-- This DDL is executed programmatically by backend/db/duckdb_store.py
-- at startup (init_duckdb).  You do not need to run it manually.
--
-- Key differences from the ClickHouse schema:
--
--   • No engine clause — DuckDB uses its own storage format.
--   • No schema prefix — tables live in the default schema.
--   • LowCardinality(String) → VARCHAR  (DuckDB handles cardinality
--     automatically through dictionary encoding).
--   • Nullable(T) → plain T  (all columns are nullable by default in
--     DuckDB unless NOT NULL is specified).
--   • Int32 → INTEGER, Float64 → DOUBLE, Date → DATE, DateTime → TIMESTAMP.
--   • No ReplacingMergeTree — deduplication is applied at query time using
--     ROW_NUMBER() OVER (PARTITION BY key ORDER BY timestamp DESC).
--     The db/duckdb_store.py duck_query() helper wraps SELECT statements on
--     these tables with the dedup CTE automatically.
--   • No PARTITION BY / ORDER BY engine keys — DuckDB organises data
--     internally; add explicit indexes if needed for large datasets.
-- ============================================================

-- ── bond_price_history ────────────────────────────────────────
-- Mirrors quant.bond_price_history in ClickHouse.
-- Deduplication key: (price_date, bond_id, portfolio_name)
-- Latest row wins (highest priced_at).
CREATE TABLE IF NOT EXISTS bond_price_history (
    -- Identity / time
    price_date              DATE,
    priced_at               TIMESTAMP DEFAULT current_timestamp,
    bond_id                 INTEGER,
    position_id             INTEGER,
    portfolio_name          VARCHAR,
    bond_type               VARCHAR,
    bond_label              VARCHAR,
    pricing_mode            VARCHAR,
    curve_snapshot_id       INTEGER,

    -- Inputs
    face_amount             DOUBLE,
    quantity                DOUBLE,
    flat_rate               DOUBLE,
    purchase_clean_price    DOUBLE,
    purchase_real_clean_price DOUBLE,
    current_cpi             DOUBLE,
    flat_inflation_rate     DOUBLE,

    -- Standard outputs
    npv                     DOUBLE,
    clean_price             DOUBLE,
    dirty_price             DOUBLE,
    accrued_interest        DOUBLE,
    ytm                     DOUBLE,
    modified_duration       DOUBLE,
    convexity               DOUBLE,

    -- TIPS-specific outputs
    index_ratio                  DOUBLE,
    inflation_adjusted_principal DOUBLE,
    real_clean_price             DOUBLE,
    real_dirty_price             DOUBLE,
    real_ytm                     DOUBLE,
    projected_final_notional     DOUBLE
);


-- ── portfolio_risk_history ────────────────────────────────────
-- Mirrors quant.portfolio_risk_history in ClickHouse.
-- Deduplication key: (metric_date, portfolio_name)
-- Latest row wins (highest calculated_at).
CREATE TABLE IF NOT EXISTS portfolio_risk_history (
    metric_date             DATE,
    calculated_at           TIMESTAMP DEFAULT current_timestamp,
    portfolio_name          VARCHAR,
    curve_snapshot_id       INTEGER,
    bond_count              INTEGER,
    tips_count              INTEGER DEFAULT 0,
    total_face_amount       DOUBLE,
    total_npv               DOUBLE,
    total_dv01              DOUBLE,
    wavg_modified_duration  DOUBLE,
    wavg_convexity          DOUBLE,
    wavg_ytm                DOUBLE
);


-- ── Deduplication pattern (applied automatically by duck_query) ───────────
--
-- For bond_price_history:
--
--   WITH _raw AS (<original SELECT>),
--   _ranked AS (
--       SELECT *, ROW_NUMBER() OVER (
--           PARTITION BY price_date, bond_id, portfolio_name
--           ORDER BY priced_at DESC
--       ) AS _rn
--       FROM _raw
--   )
--   SELECT * EXCLUDE (_rn) FROM _ranked WHERE _rn = 1
--   ORDER BY price_date DESC, priced_at DESC;
--
-- For portfolio_risk_history, the partition is (metric_date, portfolio_name)
-- and the order column is calculated_at DESC.

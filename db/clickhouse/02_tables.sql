-- ============================================================
-- 02_tables.sql
-- Run as: clickhouse-client --user default --database quant
--             --multiquery < 02_tables.sql
--
-- Nullable columns must NOT appear in ORDER BY (ClickHouse
-- requires allow_nullable_key=1 otherwise, which is not
-- recommended for ReplacingMergeTree).  All Nullable columns
-- are kept out of the sort key.
-- ============================================================

-- ── bond_price_history ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS quant.bond_price_history
(
    -- When / identity
    price_date              Date,
    priced_at               DateTime        DEFAULT now(),
    bond_id                 Int32,
    position_id             Nullable(Int32),      -- NOT in ORDER BY
    portfolio_name          LowCardinality(String),
    bond_type               LowCardinality(String),
    bond_label              String,
    pricing_mode            LowCardinality(String),

    -- Curve link
    curve_snapshot_id       Nullable(Int32),

    -- Inputs
    face_amount             Float64,
    quantity                Nullable(Float64),
    flat_rate               Nullable(Float64),
    purchase_clean_price    Nullable(Float64),
    purchase_real_clean_price Nullable(Float64),
    current_cpi             Nullable(Float64),
    flat_inflation_rate     Nullable(Float64),

    -- Standard outputs
    npv                     Float64,
    clean_price             Float64,
    dirty_price             Float64,
    accrued_interest        Float64,
    ytm                     Nullable(Float64),
    modified_duration       Nullable(Float64),
    convexity               Nullable(Float64),

    -- TIPS-specific outputs
    index_ratio                  Nullable(Float64),
    inflation_adjusted_principal Nullable(Float64),
    real_clean_price             Nullable(Float64),
    real_dirty_price             Nullable(Float64),
    real_ytm                     Nullable(Float64),
    projected_final_notional     Nullable(Float64)
)
ENGINE = ReplacingMergeTree(priced_at)
PARTITION BY toYYYYMM(price_date)
ORDER BY (price_date, bond_id, portfolio_name)   -- no Nullable columns here
SETTINGS index_granularity = 8192;


-- ── portfolio_risk_history ────────────────────────────────────
CREATE TABLE IF NOT EXISTS quant.portfolio_risk_history
(
    metric_date             Date,
    calculated_at           DateTime        DEFAULT now(),
    portfolio_name          LowCardinality(String),
    curve_snapshot_id       Nullable(Int32),

    bond_count              Int32,
    tips_count              Int32           DEFAULT 0,

    total_face_amount       Float64,
    total_npv               Float64,
    total_dv01              Nullable(Float64),
    wavg_modified_duration  Nullable(Float64),
    wavg_convexity          Nullable(Float64),
    wavg_ytm                Nullable(Float64)
)
ENGINE = ReplacingMergeTree(calculated_at)
PARTITION BY toYYYYMM(metric_date)
ORDER BY (metric_date, portfolio_name)
SETTINGS index_granularity = 8192;

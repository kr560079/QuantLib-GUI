-- ============================================================
-- db/sqlite/01_schema.sql  — REFERENCE ONLY
--
-- This DDL is executed programmatically by backend/db/sqlite_store.py
-- at startup (init_sqlite).  You do not need to run it manually.
--
-- Key differences from the PostgreSQL schema:
--
--   • No schema prefix — all tables live in the default (main) schema.
--   • SERIAL → INTEGER PRIMARY KEY  (SQLite auto-assigns rowid).
--   • TIMESTAMPTZ → TEXT  (stored as ISO 8601 strings).
--   • BOOLEAN → INTEGER  (0 = false, 1 = true).
--   • JSONB → TEXT  (JSON stored as plain text).
--   • DISTINCT ON (PostgreSQL extension) not supported — v_curve_latest_snapshot
--     uses a correlated subquery instead.
--   • The three PostgreSQL stored functions
--     (fn_save_bond_position, fn_bulk_load_positions, fn_save_curve_snapshot)
--     are implemented in Python (LocalConnection._save_bond_position, etc.)
--     rather than as SQLite functions.
--   • Partial unique indexes (WHERE col IS NOT NULL) ARE supported in SQLite
--     since version 3.8.9, so the ISIN / CUSIP uniqueness constraints are
--     preserved.
-- ============================================================

-- ── bond_definitions ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS bond_definitions (
    bond_id                  INTEGER PRIMARY KEY,
    bond_type                TEXT    NOT NULL CHECK(bond_type IN ('fixed','zero','tips')),
    label                    TEXT,
    cusip                    TEXT,
    isin                     TEXT,
    ticker                   TEXT,
    issue_date               TEXT    NOT NULL,
    maturity_date            TEXT    NOT NULL,
    face_amount              REAL    NOT NULL DEFAULT 100.0,
    redemption               REAL    NOT NULL DEFAULT 100.0,
    settlement_days          INTEGER NOT NULL DEFAULT 2,
    calendar                 TEXT    NOT NULL DEFAULT 'TARGET',
    coupon_rate              REAL,
    frequency                TEXT,
    day_count                TEXT,
    business_day_convention  TEXT,
    real_coupon_rate         REAL,
    base_cpi                 REAL,
    observation_lag_months   INTEGER,
    is_active                INTEGER NOT NULL DEFAULT 1,
    notes                    TEXT,
    created_at               TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now')),
    updated_at               TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now')),
    CONSTRAINT chk_bond_dates CHECK (maturity_date > issue_date)
);

CREATE INDEX IF NOT EXISTS ix_bond_def_isin   ON bond_definitions(isin)  WHERE isin  IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_bond_def_cusip  ON bond_definitions(cusip) WHERE cusip IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_bond_isin
    ON bond_definitions(isin)  WHERE isin  IS NOT NULL AND is_active = 1;
CREATE UNIQUE INDEX IF NOT EXISTS uq_bond_cusip
    ON bond_definitions(cusip) WHERE cusip IS NOT NULL AND is_active = 1;


-- ── bond_positions ────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS bond_positions (
    position_id                  INTEGER PRIMARY KEY,
    bond_id                      INTEGER NOT NULL REFERENCES bond_definitions(bond_id),
    portfolio_name               TEXT    NOT NULL DEFAULT 'default',
    position_date                TEXT    NOT NULL DEFAULT (date('now')),
    quantity                     REAL    NOT NULL,
    pricing_mode                 TEXT    NOT NULL DEFAULT 'rate'
                                 CHECK(pricing_mode IN ('rate','market')),
    flat_rate                    REAL,
    purchase_date                TEXT,
    purchase_clean_price         REAL,
    purchase_real_clean_price    REAL,
    purchase_inflation_factor    REAL,
    current_cpi                  REAL,
    flat_inflation_rate          REAL,
    real_discount_rate           REAL,
    notes                        TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now'))
);

CREATE INDEX IF NOT EXISTS ix_bond_pos_bond      ON bond_positions(bond_id);
CREATE INDEX IF NOT EXISTS ix_bond_pos_portfolio ON bond_positions(portfolio_name);
CREATE INDEX IF NOT EXISTS ix_bond_pos_date      ON bond_positions(position_date);


-- ── curve_definitions ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS curve_definitions (
    curve_id     INTEGER PRIMARY KEY,
    curve_name   TEXT    NOT NULL,
    curve_type   TEXT    NOT NULL CHECK(curve_type IN ('bootstrap','fit')),
    description  TEXT,
    is_active    INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now')),
    updated_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now'))
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_curve_name
    ON curve_definitions(curve_name) WHERE is_active = 1;


-- ── curve_quotes ──────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS curve_quotes (
    quote_id         INTEGER PRIMARY KEY,
    curve_id         INTEGER NOT NULL REFERENCES curve_definitions(curve_id) ON DELETE CASCADE,
    instrument_type  TEXT    NOT NULL CHECK(instrument_type IN ('deposit','swap','bond')),
    quote_date       TEXT    NOT NULL DEFAULT (date('now')),
    term             TEXT,
    rate             REAL,
    maturity_date    TEXT,
    coupon_rate      REAL,
    price            REAL,
    frequency        TEXT,
    is_active        INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now'))
);

CREATE INDEX IF NOT EXISTS ix_curve_quotes_curve ON curve_quotes(curve_id);
CREATE INDEX IF NOT EXISTS ix_curve_quotes_date  ON curve_quotes(quote_date);


-- ── curve_snapshots ───────────────────────────────────────────
CREATE TABLE IF NOT EXISTS curve_snapshots (
    snapshot_id      INTEGER PRIMARY KEY,
    curve_id         INTEGER NOT NULL REFERENCES curve_definitions(curve_id),
    reference_date   TEXT    NOT NULL,
    curve_type       TEXT    NOT NULL,
    interpolation    TEXT,
    fit_method       TEXT,
    fit_parameters   TEXT,    -- JSON as text (no JSONB in SQLite)
    fit_iterations   INTEGER,
    created_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now'))
);

CREATE INDEX IF NOT EXISTS ix_snap_curve ON curve_snapshots(curve_id);
CREATE INDEX IF NOT EXISTS ix_snap_ref   ON curve_snapshots(reference_date);


-- ── curve_snapshot_points ─────────────────────────────────────
CREATE TABLE IF NOT EXISTS curve_snapshot_points (
    point_id         INTEGER PRIMARY KEY,
    snapshot_id      INTEGER NOT NULL REFERENCES curve_snapshots(snapshot_id) ON DELETE CASCADE,
    tenor            TEXT    NOT NULL,
    target_date      TEXT    NOT NULL,
    years            REAL    NOT NULL,
    zero_rate        REAL    NOT NULL,
    discount_factor  REAL    NOT NULL,
    forward_rate     REAL    NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_snap_pts_snap ON curve_snapshot_points(snapshot_id);


-- ── Views ─────────────────────────────────────────────────────

CREATE VIEW IF NOT EXISTS v_positions_detail AS
SELECT
    p.position_id, p.portfolio_name, p.position_date, p.quantity,
    p.pricing_mode, p.flat_rate, p.purchase_date, p.purchase_clean_price,
    p.purchase_real_clean_price, p.purchase_inflation_factor,
    p.current_cpi, p.flat_inflation_rate, p.real_discount_rate,
    p.notes AS position_notes, p.created_at, p.updated_at,
    b.bond_id, b.bond_type, b.label, b.cusip, b.isin, b.ticker,
    b.issue_date, b.maturity_date, b.face_amount, b.redemption,
    b.settlement_days, b.calendar, b.coupon_rate, b.frequency,
    b.day_count, b.business_day_convention, b.real_coupon_rate,
    b.base_cpi, b.observation_lag_months, b.notes AS bond_notes
FROM bond_positions p
JOIN bond_definitions b ON b.bond_id = p.bond_id
WHERE b.is_active = 1;


-- SQLite does not support DISTINCT ON — rewrite as correlated subquery.
CREATE VIEW IF NOT EXISTS v_curve_latest_snapshot AS
SELECT
    s.snapshot_id, s.curve_id, d.curve_name,
    d.curve_type AS definition_type,
    s.reference_date, s.curve_type AS snapshot_type,
    s.interpolation, s.fit_method, s.fit_parameters, s.fit_iterations,
    s.created_at
FROM curve_snapshots s
JOIN curve_definitions d ON d.curve_id = s.curve_id
WHERE s.snapshot_id = (
    SELECT snapshot_id FROM curve_snapshots cs
    WHERE cs.curve_id = s.curve_id
    ORDER BY cs.created_at DESC LIMIT 1
);

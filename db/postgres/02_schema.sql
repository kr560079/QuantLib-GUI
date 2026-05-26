-- ============================================================
-- 02_schema.sql
-- Run as: psql -U quant_su -d qlgui -f 02_schema.sql
--
-- Creates the quant schema, all tables, indexes, views,
-- and helper functions/stored procedures.
-- ============================================================

SET search_path = quant, public;

-- ── Schema ───────────────────────────────────────────────────
CREATE SCHEMA IF NOT EXISTS quant AUTHORIZATION quant_owner;


-- ════════════════════════════════════════════════════════════
-- TABLES
-- ════════════════════════════════════════════════════════════

-- ── bond_definitions ─────────────────────────────────────────
-- Static bond terms (security master).
-- One row per unique bond.  Reused across multiple positions.
CREATE TABLE IF NOT EXISTS quant.bond_definitions (
    bond_id                  SERIAL          PRIMARY KEY,
    bond_type                VARCHAR(10)     NOT NULL
                             CHECK (bond_type IN ('fixed', 'zero', 'tips')),
    label                    VARCHAR(200),               -- friendly name, e.g. "UST 4.5% Jan-2029"
    cusip                    VARCHAR(9),
    isin                     VARCHAR(12),
    ticker                   VARCHAR(20),
    issue_date               DATE            NOT NULL,
    maturity_date            DATE            NOT NULL,
    face_amount              NUMERIC(18,4)   NOT NULL DEFAULT 100.0,
    redemption               NUMERIC(18,4)   NOT NULL DEFAULT 100.0,
    settlement_days          SMALLINT        NOT NULL DEFAULT 2,
    calendar                 VARCHAR(20)     NOT NULL DEFAULT 'TARGET',

    -- Fixed-rate fields (NULL for zero-coupon; TIPS uses real_coupon_rate instead)
    coupon_rate              NUMERIC(10,8),
    frequency                VARCHAR(15),    -- Annual / Semiannual / Quarterly / Monthly
    day_count                VARCHAR(20),    -- ActualActual / Actual360 / Actual365 / Thirty360
    business_day_convention  VARCHAR(20),    -- ModifiedFollowing / Following / Unadjusted

    -- TIPS-specific fields
    real_coupon_rate         NUMERIC(10,8),
    base_cpi                 NUMERIC(10,4),
    observation_lag_months   SMALLINT,

    -- Metadata
    is_active                BOOLEAN         NOT NULL DEFAULT TRUE,
    notes                    TEXT,
    created_at               TIMESTAMPTZ     NOT NULL DEFAULT now(),
    updated_at               TIMESTAMPTZ     NOT NULL DEFAULT now(),

    CONSTRAINT chk_bond_dates  CHECK (maturity_date > issue_date),
    CONSTRAINT chk_bond_type_fields CHECK (
        (bond_type = 'fixed' AND coupon_rate IS NOT NULL)
        OR (bond_type = 'zero')
        OR (bond_type = 'tips' AND real_coupon_rate IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS ix_bond_def_type   ON quant.bond_definitions(bond_type);
CREATE INDEX IF NOT EXISTS ix_bond_def_isin   ON quant.bond_definitions(isin)  WHERE isin  IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_bond_def_cusip  ON quant.bond_definitions(cusip) WHERE cusip IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_bond_isin  ON quant.bond_definitions(isin)  WHERE isin  IS NOT NULL AND is_active;
CREATE UNIQUE INDEX IF NOT EXISTS uq_bond_cusip ON quant.bond_definitions(cusip) WHERE cusip IS NOT NULL AND is_active;


-- ── bond_positions ────────────────────────────────────────────
-- One row = one position held in a portfolio.
-- Pricing parameters are stored with the position so the system
-- can reprice using exactly the same inputs.
CREATE TABLE IF NOT EXISTS quant.bond_positions (
    position_id                  SERIAL        PRIMARY KEY,
    bond_id                      INTEGER       NOT NULL
                                 REFERENCES quant.bond_definitions(bond_id)
                                 ON DELETE RESTRICT,
    portfolio_name               VARCHAR(100)  NOT NULL DEFAULT 'default',
    position_date                DATE          NOT NULL DEFAULT CURRENT_DATE,
    quantity                     NUMERIC(18,4) NOT NULL,  -- units (face-amount notional)

    -- Pricing mode and parameters carried with the position
    pricing_mode                 VARCHAR(10)   NOT NULL DEFAULT 'rate'
                                 CHECK (pricing_mode IN ('rate', 'market')),
    flat_rate                    NUMERIC(10,8),           -- rate-mode: flat discount rate

    -- Secondary-market purchase data (fixed / zero)
    purchase_date                DATE,
    purchase_clean_price         NUMERIC(10,6),

    -- TIPS secondary-market data
    purchase_real_clean_price    NUMERIC(10,6),
    purchase_inflation_factor    NUMERIC(10,8),
    current_cpi                  NUMERIC(10,4),
    flat_inflation_rate          NUMERIC(10,8),
    real_discount_rate           NUMERIC(10,8),           -- TIPS rate-mode

    notes                        TEXT,
    created_at                   TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at                   TIMESTAMPTZ   NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_bond_pos_bond      ON quant.bond_positions(bond_id);
CREATE INDEX IF NOT EXISTS ix_bond_pos_portfolio ON quant.bond_positions(portfolio_name);
CREATE INDEX IF NOT EXISTS ix_bond_pos_date      ON quant.bond_positions(position_date);


-- ── curve_definitions ─────────────────────────────────────────
-- Named yield curves.  Stores the curve specification (type /
-- interpolation).  Actual market quotes are in curve_quotes.
CREATE TABLE IF NOT EXISTS quant.curve_definitions (
    curve_id     SERIAL        PRIMARY KEY,
    curve_name   VARCHAR(100)  NOT NULL,
    curve_type   VARCHAR(20)   NOT NULL
                 CHECK (curve_type IN ('bootstrap', 'fit')),
    description  TEXT,
    is_active    BOOLEAN       NOT NULL DEFAULT TRUE,
    created_at   TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ   NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_curve_name
    ON quant.curve_definitions(curve_name)
    WHERE is_active;


-- ── curve_quotes ──────────────────────────────────────────────
-- Market inputs used to build a curve.
-- instrument_type = 'deposit' | 'swap' | 'bond'
CREATE TABLE IF NOT EXISTS quant.curve_quotes (
    quote_id         SERIAL        PRIMARY KEY,
    curve_id         INTEGER       NOT NULL
                     REFERENCES quant.curve_definitions(curve_id)
                     ON DELETE CASCADE,
    instrument_type  VARCHAR(10)   NOT NULL
                     CHECK (instrument_type IN ('deposit', 'swap', 'bond')),
    quote_date       DATE          NOT NULL DEFAULT CURRENT_DATE,

    -- Deposit / swap fields
    term             VARCHAR(5),      -- 3M, 6M, 1Y, …
    rate             NUMERIC(10,8),   -- decimal, e.g. 0.0315

    -- Bond (parametric fit) fields
    maturity_date    DATE,
    coupon_rate      NUMERIC(10,8),
    price            NUMERIC(10,6),
    frequency        VARCHAR(15),     -- Annual / Semiannual / Quarterly

    is_active        BOOLEAN         NOT NULL DEFAULT TRUE,
    created_at       TIMESTAMPTZ     NOT NULL DEFAULT now(),

    CONSTRAINT chk_depo_swap_term CHECK (
        instrument_type NOT IN ('deposit','swap') OR (term IS NOT NULL AND rate IS NOT NULL)
    ),
    CONSTRAINT chk_bond_quote CHECK (
        instrument_type <> 'bond'
        OR (maturity_date IS NOT NULL AND coupon_rate IS NOT NULL AND price IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS ix_curve_quotes_curve ON quant.curve_quotes(curve_id);
CREATE INDEX IF NOT EXISTS ix_curve_quotes_date  ON quant.curve_quotes(quote_date);


-- ── curve_snapshots ───────────────────────────────────────────
-- Metadata for one "built" curve.  Points are in curve_snapshot_points.
CREATE TABLE IF NOT EXISTS quant.curve_snapshots (
    snapshot_id      SERIAL        PRIMARY KEY,
    curve_id         INTEGER       NOT NULL
                     REFERENCES quant.curve_definitions(curve_id)
                     ON DELETE RESTRICT,
    reference_date   DATE          NOT NULL,
    curve_type       VARCHAR(20)   NOT NULL,   -- e.g. 'Bootstrap/LogLinear'
    interpolation    VARCHAR(20),
    fit_method       VARCHAR(30),
    fit_parameters   JSONB,                    -- {c0:…, c1:…} for parametric
    fit_iterations   INTEGER,
    created_at       TIMESTAMPTZ   NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_snap_curve  ON quant.curve_snapshots(curve_id);
CREATE INDEX IF NOT EXISTS ix_snap_ref    ON quant.curve_snapshots(reference_date);


-- ── curve_snapshot_points ─────────────────────────────────────
-- The sampled curve data at standard tenors.
CREATE TABLE IF NOT EXISTS quant.curve_snapshot_points (
    point_id         SERIAL        PRIMARY KEY,
    snapshot_id      INTEGER       NOT NULL
                     REFERENCES quant.curve_snapshots(snapshot_id)
                     ON DELETE CASCADE,
    tenor            VARCHAR(5)    NOT NULL,   -- 3M, 6M, 1Y, …
    target_date      DATE          NOT NULL,
    years            NUMERIC(8,4)  NOT NULL,
    zero_rate        NUMERIC(12,8) NOT NULL,   -- percent
    discount_factor  NUMERIC(12,8) NOT NULL,
    forward_rate     NUMERIC(12,8) NOT NULL    -- percent
);

CREATE INDEX IF NOT EXISTS ix_snap_pts_snap ON quant.curve_snapshot_points(snapshot_id);


-- ════════════════════════════════════════════════════════════
-- TRIGGER: auto-update updated_at
-- ════════════════════════════════════════════════════════════

CREATE OR REPLACE FUNCTION quant.set_updated_at()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_bond_def_upd') THEN
        CREATE TRIGGER trg_bond_def_upd
            BEFORE UPDATE ON quant.bond_definitions
            FOR EACH ROW EXECUTE FUNCTION quant.set_updated_at();
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_bond_pos_upd') THEN
        CREATE TRIGGER trg_bond_pos_upd
            BEFORE UPDATE ON quant.bond_positions
            FOR EACH ROW EXECUTE FUNCTION quant.set_updated_at();
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_curve_def_upd') THEN
        CREATE TRIGGER trg_curve_def_upd
            BEFORE UPDATE ON quant.curve_definitions
            FOR EACH ROW EXECUTE FUNCTION quant.set_updated_at();
    END IF;
END;
$$;


-- ════════════════════════════════════════════════════════════
-- VIEWS
-- ════════════════════════════════════════════════════════════

-- Positions with full bond details (used by the UI list)
CREATE OR REPLACE VIEW quant.v_positions_detail AS
SELECT
    p.position_id,
    p.portfolio_name,
    p.position_date,
    p.quantity,
    p.pricing_mode,
    p.flat_rate,
    p.purchase_date,
    p.purchase_clean_price,
    p.purchase_real_clean_price,
    p.purchase_inflation_factor,
    p.current_cpi,
    p.flat_inflation_rate,
    p.real_discount_rate,
    p.notes             AS position_notes,
    p.created_at,
    p.updated_at,
    b.bond_id,
    b.bond_type,
    b.label,
    b.cusip,
    b.isin,
    b.ticker,
    b.issue_date,
    b.maturity_date,
    b.face_amount,
    b.redemption,
    b.settlement_days,
    b.calendar,
    b.coupon_rate,
    b.frequency,
    b.day_count,
    b.business_day_convention,
    b.real_coupon_rate,
    b.base_cpi,
    b.observation_lag_months,
    b.notes             AS bond_notes
FROM quant.bond_positions  p
JOIN quant.bond_definitions b ON b.bond_id = p.bond_id
WHERE b.is_active;


-- Most-recent snapshot per curve (for "latest curve" queries)
CREATE OR REPLACE VIEW quant.v_curve_latest_snapshot AS
SELECT DISTINCT ON (s.curve_id)
    s.snapshot_id,
    s.curve_id,
    d.curve_name,
    d.curve_type    AS definition_type,
    s.reference_date,
    s.curve_type    AS snapshot_type,
    s.interpolation,
    s.fit_method,
    s.fit_parameters,
    s.fit_iterations,
    s.created_at
FROM quant.curve_snapshots  s
JOIN quant.curve_definitions d ON d.curve_id = s.curve_id
ORDER BY s.curve_id, s.created_at DESC;


-- ════════════════════════════════════════════════════════════
-- FUNCTIONS
-- ════════════════════════════════════════════════════════════

-- ── fn_save_bond_position ─────────────────────────────────────
-- Atomically:
--   1. Look up an existing active bond_definition by ISIN or CUSIP.
--   2. If none found, insert a new bond_definition.
--   3. Insert a bond_position referencing it.
-- Returns the bond_id and position_id.
--
-- Call with two JSONB objects:
--   p_bond     — bond definition fields
--   p_position — position fields
CREATE OR REPLACE FUNCTION quant.fn_save_bond_position(
    p_bond     JSONB,
    p_position JSONB
)
RETURNS TABLE(out_bond_id INT, out_position_id INT)
LANGUAGE plpgsql AS $$
DECLARE
    v_bond_id  INT;
    v_pos_id   INT;
    v_isin     TEXT := NULLIF(trim(p_bond->>'isin'),  '');
    v_cusip    TEXT := NULLIF(trim(p_bond->>'cusip'), '');
BEGIN
    -- 1. Try to reuse existing bond
    IF v_isin IS NOT NULL THEN
        SELECT bond_id INTO v_bond_id
        FROM quant.bond_definitions
        WHERE isin = v_isin AND is_active
        LIMIT 1;
    END IF;

    IF v_bond_id IS NULL AND v_cusip IS NOT NULL THEN
        SELECT bond_id INTO v_bond_id
        FROM quant.bond_definitions
        WHERE cusip = v_cusip AND is_active
        LIMIT 1;
    END IF;

    -- 2. Insert new bond definition if not found
    IF v_bond_id IS NULL THEN
        INSERT INTO quant.bond_definitions (
            bond_type, label, cusip, isin, ticker,
            issue_date, maturity_date, face_amount, redemption,
            settlement_days, calendar,
            coupon_rate, frequency, day_count, business_day_convention,
            real_coupon_rate, base_cpi, observation_lag_months, notes
        ) VALUES (
            p_bond->>'bond_type',
            NULLIF(trim(p_bond->>'label'), ''),
            NULLIF(trim(p_bond->>'cusip'), ''),
            NULLIF(trim(p_bond->>'isin'),  ''),
            NULLIF(trim(p_bond->>'ticker'), ''),
            (p_bond->>'issue_date')::DATE,
            (p_bond->>'maturity_date')::DATE,
            COALESCE((p_bond->>'face_amount')::NUMERIC, 100),
            COALESCE((p_bond->>'redemption')::NUMERIC,  100),
            COALESCE((p_bond->>'settlement_days')::INT, 2),
            COALESCE(NULLIF(p_bond->>'calendar', ''), 'TARGET'),
            (p_bond->>'coupon_rate')::NUMERIC,
            NULLIF(p_bond->>'frequency', ''),
            NULLIF(p_bond->>'day_count', ''),
            NULLIF(p_bond->>'business_day_convention', ''),
            (p_bond->>'real_coupon_rate')::NUMERIC,
            (p_bond->>'base_cpi')::NUMERIC,
            (p_bond->>'observation_lag_months')::INT,
            NULLIF(p_bond->>'notes', '')
        )
        RETURNING bond_id INTO v_bond_id;
    END IF;

    -- 3. Insert position
    INSERT INTO quant.bond_positions (
        bond_id, portfolio_name, position_date, quantity,
        pricing_mode, flat_rate,
        purchase_date, purchase_clean_price,
        purchase_real_clean_price, purchase_inflation_factor,
        current_cpi, flat_inflation_rate, real_discount_rate, notes
    ) VALUES (
        v_bond_id,
        COALESCE(NULLIF(p_position->>'portfolio_name',''), 'default'),
        COALESCE((p_position->>'position_date')::DATE, CURRENT_DATE),
        (p_position->>'quantity')::NUMERIC,
        COALESCE(NULLIF(p_position->>'pricing_mode',''), 'rate'),
        (p_position->>'flat_rate')::NUMERIC,
        (p_position->>'purchase_date')::DATE,
        (p_position->>'purchase_clean_price')::NUMERIC,
        (p_position->>'purchase_real_clean_price')::NUMERIC,
        (p_position->>'purchase_inflation_factor')::NUMERIC,
        (p_position->>'current_cpi')::NUMERIC,
        (p_position->>'flat_inflation_rate')::NUMERIC,
        (p_position->>'real_discount_rate')::NUMERIC,
        NULLIF(p_position->>'notes', '')
    )
    RETURNING position_id INTO v_pos_id;

    RETURN QUERY SELECT v_bond_id, v_pos_id;
END;
$$;


-- ── fn_save_curve_snapshot ────────────────────────────────────
-- Atomically inserts a curve_snapshot row and all its points.
-- p_points is a JSON array whose elements match the API CurvePoint
-- response: {tenor, date, years, zero_rate, discount_factor, forward_rate}
-- Returns the new snapshot_id.
CREATE OR REPLACE FUNCTION quant.fn_save_curve_snapshot(
    p_curve_id      INT,
    p_ref_date      DATE,
    p_curve_type    TEXT,
    p_interpolation TEXT,
    p_fit_method    TEXT,
    p_parameters    JSONB,
    p_iterations    INT,
    p_points        JSONB
)
RETURNS INT
LANGUAGE plpgsql AS $$
DECLARE
    v_snap_id INT;
    v_pt      JSONB;
BEGIN
    INSERT INTO quant.curve_snapshots (
        curve_id, reference_date, curve_type,
        interpolation, fit_method, fit_parameters, fit_iterations
    ) VALUES (
        p_curve_id, p_ref_date, p_curve_type,
        p_interpolation, p_fit_method, p_parameters, p_iterations
    )
    RETURNING snapshot_id INTO v_snap_id;

    FOR v_pt IN SELECT * FROM jsonb_array_elements(p_points)
    LOOP
        INSERT INTO quant.curve_snapshot_points (
            snapshot_id, tenor, target_date, years,
            zero_rate, discount_factor, forward_rate
        ) VALUES (
            v_snap_id,
            v_pt->>'tenor',
            (v_pt->>'date')::DATE,       -- matches API field name 'date'
            (v_pt->>'years')::NUMERIC,
            (v_pt->>'zero_rate')::NUMERIC,
            (v_pt->>'discount_factor')::NUMERIC,
            (v_pt->>'forward_rate')::NUMERIC
        );
    END LOOP;

    RETURN v_snap_id;
END;
$$;


-- ── fn_bulk_load_positions ────────────────────────────────────
-- Convenience wrapper called once per CSV row by the backend.
-- Identical logic to fn_save_bond_position but accepts flat params
-- for easier Python binding (avoids building JSONB on the Python side
-- for bulk loads — though the single-row function also works fine).
-- Reuses fn_save_bond_position internally.
CREATE OR REPLACE FUNCTION quant.fn_bulk_load_positions(
    p_rows JSONB   -- array of {bond:{…}, position:{…}} objects
)
RETURNS TABLE(row_num INT, out_bond_id INT, out_position_id INT, err TEXT)
LANGUAGE plpgsql AS $$
DECLARE
    v_idx  INT := 0;
    v_row  JSONB;
    v_bid  INT;
    v_pid  INT;
BEGIN
    FOR v_row IN SELECT * FROM jsonb_array_elements(p_rows)
    LOOP
        v_idx := v_idx + 1;
        BEGIN
            SELECT r.out_bond_id, r.out_position_id
            INTO v_bid, v_pid
            FROM quant.fn_save_bond_position(v_row->'bond', v_row->'position') r;

            RETURN QUERY SELECT v_idx, v_bid, v_pid, NULL::TEXT;
        EXCEPTION WHEN OTHERS THEN
            RETURN QUERY SELECT v_idx, NULL::INT, NULL::INT, SQLERRM;
        END;
    END LOOP;
END;
$$;

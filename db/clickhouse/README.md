# ClickHouse — quant Database Setup

## Prerequisites
- ClickHouse 23+ on Rocky Linux 9
- `clickhouse-client` with admin access (default user or configured admin)

## Execution order

```bash
# Step 1 — create database and application user
clickhouse-client --user default --password '' \
    --multiquery < 01_user_database.sql

# Step 2 — create tables
clickhouse-client --user default --password '' \
    --database quant \
    --multiquery < 02_tables.sql
```

Or interactively:
```bash
clickhouse-client --user default --password ''
# then paste each file contents
```

## Accounts created

| User | Database | Purpose |
|------|----------|---------|
| `quant_app` | `quant` | Application user — INSERT + SELECT only |

Change the password in `01_user_database.sql` before running (search `CHANGE_ME`).

## Table summary (database `quant`)

| Table | Engine | Partition | Notes |
|-------|--------|-----------|-------|
| `bond_price_history` | MergeTree | YYYYMM of price_date | One row per bond pricing run |
| `portfolio_risk_history` | MergeTree | YYYYMM of metric_date | Aggregated portfolio risk snapshots |

## Notes
- ClickHouse stores reference IDs (`bond_id`, `position_id`, `snapshot_id`) that
  link back to PostgreSQL — no FK enforcement in ClickHouse.
- Both tables use `ReplacingMergeTree` so duplicate rows (same primary key) are
  deduplicated in background merges.  The latest version wins.
- TIPS-specific columns (`index_ratio`, `real_ytm`, etc.) are `Nullable(Float64)`.

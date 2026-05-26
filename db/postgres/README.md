# PostgreSQL — quant Schema Setup

## Prerequisites
- PostgreSQL 15+ on Rocky Linux 9
- Superuser (`postgres`) access to run the roles script

## Execution order

Run as the **`postgres`** superuser:

```bash
psql -U postgres -f 01_roles.sql
```

Run as **`quant_su`** (the schema owner created in step 1):

```bash
psql -U quant_su -d qlgui -f 02_schema.sql
```

Grant app-level permissions (run as `postgres` or `quant_su`):

```bash
psql -U quant_su -d qlgui -f 03_permissions.sql
```

## Accounts created

| Login | Role | Purpose |
|-------|------|---------|
| `quant_su` | `quant_owner` | DBA / schema owner — run DDL, migrations |
| `quant_ui` | `quant_app` | Application user — minimal SELECT/INSERT/EXECUTE |

## Object summary (schema `quant`)

| Object | Type | Notes |
|--------|------|-------|
| `bond_definitions` | Table | Bond static data (issue, maturity, coupon, etc.) |
| `bond_positions` | Table | Portfolio positions linked to bond_definitions |
| `curve_definitions` | Table | Named curve (bootstrap or parametric fit) |
| `curve_quotes` | Table | Market inputs for building a curve |
| `curve_snapshots` | Table | Output metadata of a built curve |
| `curve_snapshot_points` | Table | Sampled points (tenor/zero/fwd/df) for a snapshot |
| `v_positions_detail` | View | Positions joined with bond details |
| `v_curve_latest_snapshot` | View | Most-recent snapshot per curve |
| `fn_save_bond_position` | Function | Upsert bond_definition + insert position atomically |
| `fn_save_curve_snapshot` | Function | Insert snapshot + all points atomically |
| `set_updated_at` | Function | Trigger helper to maintain updated_at timestamps |

## Changing passwords

Edit `01_roles.sql` before running — search for `CHANGE_ME` placeholders.
After first run you can change passwords with:

```sql
ALTER ROLE quant_su WITH PASSWORD 'new-password';
ALTER ROLE quant_ui WITH PASSWORD 'new-password';
```

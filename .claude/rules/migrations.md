---
paths:
  - "db/migrations/*.sql"
---

# Migration rules

- New file only, next free number after the files and the reserved rows in `docs/CONTRACTS.md` "Migrations"; reserve the row first. `001_initial_schema.sql` and every applied file are never edited.
- Every new table has `tenant_id UUID NOT NULL REFERENCES tenants(id)`; unique constraints and indexes start with `tenant_id`.
- New columns on existing tables are nullable or have a default; guards use `IF NOT EXISTS`.
- No data-destroying statements in a feature migration.

---
name: add-migration
description: "Add a new numbered SQL migration with tenant_id rules, reserve its number in CONTRACTS, and add the matching repository queries and tests. Use for /add-migration <name — tables/columns and purpose> or when a feature needs a schema change."
argument-hint: "<short_name — what changes in the schema>"
---

# add-migration

**You are the data engineer. Schema changes arrive only as new files, every row belongs to a tenant, and the migration runs once on a database that already has data.**

1. **Number it.** `ls db/migrations` and the "Migrations (reserved numbers)" table in `docs/CONTRACTS.md`; take the next number after the highest file and after every reserved row (005 and 010 are reserved). Add the row to that table first. Existing files are never edited.
2. **Write** `db/migrations/NNN_<short_name>.sql` modelled on `015_post_call_processing.sql`: a header comment saying what and why; `tenant_id UUID NOT NULL REFERENCES tenants(id)` on every new table; unique constraints and indexes that start with `tenant_id`; `IF NOT EXISTS` guards; new columns on existing tables nullable or with a default; money as `NUMERIC`; timestamps `TIMESTAMPTZ DEFAULT now()`.
3. **Backfill** in the same file only when cheap and deterministic; otherwise note it in the reply as a follow-up job.
4. **Queries** in the feature's `repository.py`: tenant first, parameters only.
5. **Apply locally** from the main checkout: `docker compose run --rm migrate` (or `.venv/bin/python -m shared.database.migrate` with the compose DB up). Done when `schema_migrations` lists the file. If the DB is not running, say the migration was not applied.
6. **Test**: a repository test against the compose DB (skips when unreachable) proving tenant isolation — tenant A's insert is invisible to tenant B's query — plus the unique/conflict rule. Run § Verify quick.

Reply with the file name, the CONTRACTS row, whether it was applied, and verify results. No `DROP` of data in a feature migration; destructive changes are their own reviewed change.

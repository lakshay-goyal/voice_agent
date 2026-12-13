-- =====================================================================
--  006 - Call dispatcher: duplicate-dial protection + daily quotas
--
--  README §7 "duplicate-dial risk": the old dispatcher could crash AFTER
--  the provider accepted a call but BEFORE we saved that fact, and then
--  dial the customer a second time. Now:
--    1. before calling the provider we COMMIT the job as 'dialing' with a
--       unique dial_idempotency_key ("<job id>:<attempt>")
--    2. the provider receives that key (simulator dedupes on it, Vapi
--       keeps it in metadata)
--    3. `reconcile-dials` asks the provider "do you know this key?" for jobs
--       stuck in 'dialing' -> link the call, or schedule a redial.
--
--  call_jobs.status values now: pending -> claimed -> dialing -> dialed
--  (or failed / blocked). status is plain TEXT, so no constraint changes.
-- =====================================================================


-- ---------------------------------------------------------------------
--  1. Call jobs: the key of the dial in progress + when it started
-- ---------------------------------------------------------------------
ALTER TABLE call_jobs ADD COLUMN dial_idempotency_key TEXT;
ALTER TABLE call_jobs ADD COLUMN dialing_started_at   TIMESTAMPTZ;

-- reconcile-dials looks for "jobs in 'dialing' for longer than 60 seconds"
CREATE INDEX idx_call_jobs_dialing ON call_jobs (dialing_started_at) WHERE status = 'dialing';
-- recover-stuck-jobs looks for "jobs in 'claimed' for too long"
CREATE INDEX idx_call_jobs_claimed ON call_jobs (claimed_at) WHERE status = 'claimed';


-- ---------------------------------------------------------------------
--  2. Dial attempts - one row per time we asked the provider to dial.
--     * the UNIQUE key makes "the same attempt twice" impossible
--     * counting rows per tenant per day = the tenant's daily dial quota
-- ---------------------------------------------------------------------
CREATE TABLE dial_attempts (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id             UUID NOT NULL REFERENCES tenants(id),
    call_job_id           UUID NOT NULL REFERENCES call_jobs(id),
    call_id               UUID REFERENCES calls(id),
    attempt               INT  NOT NULL,
    dial_idempotency_key  TEXT NOT NULL UNIQUE,
    status                TEXT NOT NULL DEFAULT 'dialing',  -- dialing | dialed | failed | not_found
    provider_call_id      TEXT,
    error_message         TEXT,
    started_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at           TIMESTAMPTZ
);
CREATE INDEX idx_dial_attempts_tenant_day ON dial_attempts (tenant_id, started_at);
CREATE INDEX idx_dial_attempts_job ON dial_attempts (tenant_id, call_job_id);


-- ---------------------------------------------------------------------
--  3. Quota alerts - remember that we already raised "daily quota reached"
--     for a tenant today, so ops get ONE alert per day, not one per job.
-- ---------------------------------------------------------------------
CREATE TABLE dispatch_quota_alerts (
    tenant_id   UUID NOT NULL REFERENCES tenants(id),
    quota_day   DATE NOT NULL,                       -- the day in the tenant's timezone
    raised_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, quota_day)
);


-- ---------------------------------------------------------------------
--  4. Calls: fast "how many live outbound calls does this tenant have?"
--     (concurrency limit) and "which calls missed their webhooks?"
-- ---------------------------------------------------------------------
CREATE INDEX idx_calls_live ON calls (tenant_id, status, updated_at)
    WHERE status IN ('queued', 'ringing', 'in_progress');

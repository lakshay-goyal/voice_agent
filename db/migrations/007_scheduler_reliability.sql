-- =====================================================================
--  007 - Scheduler ("Cloud Scheduler") + outbox reliability
--
--  Diagram: "Cloud Scheduler - Cron / recovery" and the RELIABILITY note
--  ("retry / DLQ / replay, reconciliation"). README section 7 listed
--  "poison outbox rows" as a known limitation; this migration fixes it.
--
--  1. scheduled_job_runs: one row per scheduler job run (timer or HTTP).
--     It is PURE INFRASTRUCTURE (a platform table, like processed_events),
--     so it has no tenant_id: one job run works for every tenant.
--     The `details` JSON keeps the job's result, e.g. how many rows the
--     retention cleanup deleted per table ("retention bookkeeping").
--  2. outbox_events.quarantined_at: a "poison" row that failed to publish
--     10 times is quarantined (copied to dead_letter_events) and the relay
--     stops trying it. last_attempt_at lets the relay back off between
--     attempts, so a short Redis outage does not burn all 10 attempts.
-- =====================================================================


-- ---------------------------------------------------------------------
--  1. Scheduler job runs
--     status: 'running' -> 'succeeded' | 'failed'
--     triggered_by: 'timer' (cron loop) | 'http' (POST /jobs/{name}/run)
-- ---------------------------------------------------------------------
CREATE TABLE scheduled_job_runs (
    id            BIGSERIAL PRIMARY KEY,
    job_name      TEXT NOT NULL,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ,
    status        TEXT NOT NULL DEFAULT 'running',
    details       JSONB NOT NULL DEFAULT '{}'::jsonb,
    triggered_by  TEXT NOT NULL DEFAULT 'timer',
    CONSTRAINT scheduled_job_runs_status_check
        CHECK (status IN ('running', 'succeeded', 'failed')),
    CONSTRAINT scheduled_job_runs_triggered_by_check
        CHECK (triggered_by IN ('timer', 'http'))
);
-- "When did job X last run?" is asked on every scheduler tick.
CREATE INDEX idx_scheduled_job_runs_job ON scheduled_job_runs (job_name, started_at DESC);


-- ---------------------------------------------------------------------
--  2. Outbox quarantine (poison rows) + retry back-off
-- ---------------------------------------------------------------------
ALTER TABLE outbox_events ADD COLUMN quarantined_at  TIMESTAMPTZ;
ALTER TABLE outbox_events ADD COLUMN last_attempt_at TIMESTAMPTZ;

-- The relay only looks at rows that are neither published nor quarantined.
CREATE INDEX idx_outbox_ready_to_publish ON outbox_events (created_at)
    WHERE published_at IS NULL AND quarantined_at IS NULL;

-- The dead-letter alert job counts unreplayed dead letters every minute.
CREATE INDEX IF NOT EXISTS idx_dead_letter_unreplayed ON dead_letter_events (id)
    WHERE replayed_at IS NULL;

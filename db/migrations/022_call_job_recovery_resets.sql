-- 022: stuck call-job recovery cap (001-architecture-revamp T16)
-- recovery_resets counts lifetime moves from claimed back to pending.
-- At MAX_STUCK_JOB_RESETS the next recovery fails the job (will_retry=false).
ALTER TABLE call_jobs ADD COLUMN IF NOT EXISTS recovery_resets INT NOT NULL DEFAULT 0;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'call_jobs_recovery_resets_not_negative') THEN
        ALTER TABLE call_jobs ADD CONSTRAINT call_jobs_recovery_resets_not_negative CHECK (recovery_resets >= 0);
    END IF;
END $$;

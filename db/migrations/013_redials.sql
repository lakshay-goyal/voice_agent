-- 013_redials.sql - automatic redial of outbound calls nobody answered (review finding F17).
--
-- WHY: a "customer-did-not-answer" / "customer-busy" / "voicemail" call used to
-- be the end of the story. The workflow engine now schedules a NEW call job a
-- bit later (see services/workflow_engine/redial_workflows.py). To stop endless
-- redials we must know how many times we already tried:
--     redial_of_job_id  -> the ORIGINAL (root) job of the chain, NULL for a normal job
--     redial_number     -> 0 for the original job, 1 for the first redial, 2 ...
-- The workflow only redials while redial_number < MAX_NO_ANSWER_REDIALS.

ALTER TABLE call_jobs
    ADD COLUMN IF NOT EXISTS redial_of_job_id UUID REFERENCES call_jobs(id),
    ADD COLUMN IF NOT EXISTS redial_number INT NOT NULL DEFAULT 0;

ALTER TABLE call_jobs
    ADD CONSTRAINT call_jobs_redial_number_not_negative CHECK (redial_number >= 0);

-- "Show me every redial of job X" (dashboard / demo) stays fast.
CREATE INDEX IF NOT EXISTS idx_call_jobs_redial_of
    ON call_jobs (tenant_id, redial_of_job_id)
    WHERE redial_of_job_id IS NOT NULL;

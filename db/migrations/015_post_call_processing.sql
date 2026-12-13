-- =====================================================================
--  015 - Call end flow + post-call processing
--
--  The call now ends in two steps (like real Vapi):
--    1. status-update "ended"   -> calls.status = 'ended'      (call.ended)
--    2. end-of-call-report      -> saved in call_reports        (call.report.received)
--  The call lifecycle finalizes the call once the report is there.
--
--  After call.finalized the post-call processor stores the conclusions:
--  customer intent, resolution status and whether a callback is needed.
-- =====================================================================

-- One end-of-call report per call, saved by the API in the webhook transaction.
CREATE TABLE call_reports (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         UUID NOT NULL REFERENCES tenants(id),
    call_id           UUID NOT NULL REFERENCES calls(id),
    ended_reason      TEXT,
    started_at        TIMESTAMPTZ,
    ended_at          TIMESTAMPTZ,
    duration_seconds  INT,
    summary           TEXT,
    transcript        TEXT,
    recording_url     TEXT,
    received_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, call_id)
);

-- Post-call conclusions on the call row (shown on the business dashboard).
ALTER TABLE calls ADD COLUMN intent             TEXT;   -- e.g. order_status, refund, product_question, support, other
ALTER TABLE calls ADD COLUMN resolution_status  TEXT;   -- resolved | unresolved | transferred | callback_scheduled | failed
ALTER TABLE calls ADD COLUMN post_processed_at  TIMESTAMPTZ;

CREATE INDEX idx_calls_tenant_intent ON calls (tenant_id, intent);

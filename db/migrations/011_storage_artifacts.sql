-- =====================================================================
--  011 - Cloud Storage artifact references + notification extras
--
--  Diagram note: "Artifact upload/download is performed by application
--  code; the database stores references". The bytes live in storage
--  (local folder / MinIO / GCS); this table only remembers WHERE.
--
--    call_artifacts : one row per stored file of a call (transcript, ...)
--    notifications  : + template (which text was used) + source_event_type
-- =====================================================================


-- ---------------------------------------------------------------------
--  1. Call artifacts - references to objects in Cloud Storage
--     storage_key always looks like 'tenants/<tenant_id>/calls/<call_id>/...'
--     UNIQUE (call_id, kind): a retried call.ended overwrites the same object
--     and never creates a second row.
-- ---------------------------------------------------------------------
CREATE TABLE call_artifacts (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     UUID NOT NULL REFERENCES tenants(id),
    call_id       UUID NOT NULL REFERENCES calls(id),
    kind          TEXT NOT NULL,                     -- 'transcript' | 'recording'
    storage_key   TEXT NOT NULL,
    content_type  TEXT NOT NULL,
    size_bytes    BIGINT NOT NULL DEFAULT 0,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (call_id, kind),
    CHECK (kind IN ('transcript', 'recording')),
    CHECK (storage_key LIKE 'tenants/%')
);
CREATE INDEX idx_call_artifacts_tenant ON call_artifacts (tenant_id);
CREATE INDEX idx_call_artifacts_tenant_call ON call_artifacts (tenant_id, call_id);
-- retention_cleanup deletes artifacts older than tenants.artifact_retention_days
CREATE INDEX idx_call_artifacts_tenant_created ON call_artifacts (tenant_id, created_at);


-- ---------------------------------------------------------------------
--  2. Notifications - remember which template / event produced each one
--     (useful in the dashboard: "call_failed_alert", "alert.raised", ...)
-- ---------------------------------------------------------------------
ALTER TABLE notifications ADD COLUMN template          TEXT;
ALTER TABLE notifications ADD COLUMN source_event_type TEXT;
CREATE INDEX idx_notifications_tenant_created ON notifications (tenant_id, created_at DESC);

-- 019: two-phase notification delivery (001-architecture-revamp T09)
-- Never resend sending rows; the notification worker repairs old claims to unknown.
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS sending_started_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_notifications_tenant_status_sending
    ON notifications (tenant_id, status, sending_started_at);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'notifications_status_check') THEN
        ALTER TABLE notifications ADD CONSTRAINT notifications_status_check
            CHECK (status IN ('pending', 'sending', 'sent', 'failed', 'unknown'));
    END IF;
END $$;

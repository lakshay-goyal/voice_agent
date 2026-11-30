-- 017: report timeouts (001-architecture-revamp T05)
-- Set once by reconciliation; call.report.missing is saved in the same transaction.
ALTER TABLE calls ADD COLUMN IF NOT EXISTS report_missing_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_calls_reconcile_open_calls
    ON calls (tenant_id, status, updated_at)
    WHERE status IN ('ended', 'forwarding');

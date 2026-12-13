-- 020: post-call progress (001-architecture-revamp T11)
-- Set only when CrmProvider.record_call_outcome returned True.
-- NULL = pending, inapplicable, or unknown CRM contact.
ALTER TABLE calls ADD COLUMN IF NOT EXISTS crm_synced_at TIMESTAMPTZ;

-- Migration 025: indexes for the queries that run while a caller is waiting.
--
-- Without them each query reads a whole tenant's history, and it gets slower every month.

-- "Was an e-mail already queued on this call?" and every other lookup by call.
CREATE INDEX IF NOT EXISTS idx_tool_invocations_tenant_call
    ON tool_invocations (tenant_id, call_id);

-- Who sent this e-mail, and does somebody else share the address?
CREATE INDEX IF NOT EXISTS idx_customers_tenant_email
    ON customers (tenant_id, lower(trim(email)));

-- E-mails that we sent to one address.
CREATE INDEX IF NOT EXISTS idx_notifications_tenant_recipient
    ON notifications (tenant_id, lower(trim(recipient)));

-- 016 - Provider tool-call ids are unique per tenant, not across tenants (001 T03).
-- Install tenant-scoped guards before removing the old global constraints.
CREATE UNIQUE INDEX IF NOT EXISTS uq_tool_invocations_tenant_provider_tool_call_id
    ON tool_invocations (tenant_id, provider_tool_call_id);
ALTER TABLE tool_invocations
    DROP CONSTRAINT IF EXISTS tool_invocations_provider_tool_call_id_key;

CREATE UNIQUE INDEX IF NOT EXISTS uq_call_transfers_tenant_provider_tool_call_id
    ON call_transfers (tenant_id, provider_tool_call_id);
ALTER TABLE call_transfers
    DROP CONSTRAINT IF EXISTS call_transfers_provider_tool_call_id_key;

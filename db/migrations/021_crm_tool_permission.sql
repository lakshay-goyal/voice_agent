-- 021 - lookup_crm_contact permission (001-architecture-revamp T12, gap G7).
-- Fail closed: only the two demo tenants get the new live CRM tool; every other tenant
-- has no row and is denied until an admin allows it (PUT /api/tool-permissions).
INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed)
SELECT tenant.id, 'lookup_crm_contact', true
FROM tenants tenant
WHERE tenant.id IN ('00000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-000000000002')
ON CONFLICT (tenant_id, tool_name) DO NOTHING;

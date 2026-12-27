-- =====================================================================
--  023 - Context agent: policies, customer memory, inbound e-mail
--
--  1. knowledge_articles.category: 'policy' articles are official company
--     rules; they are searched separately and written into the prompt.
--  2. customer_memories: what we remember about one customer of one tenant.
--  3. customer_emails: inbound e-mails (outbound ones are in notifications).
--  4. Tool permissions for the demo tenants; everybody else stays denied.
-- =====================================================================

-- ---------------------------------------------------------------------
--  1. Policies
-- ---------------------------------------------------------------------
ALTER TABLE knowledge_articles
    ADD COLUMN IF NOT EXISTS category TEXT NOT NULL DEFAULT 'help' CHECK (category IN ('help', 'policy'));
CREATE INDEX IF NOT EXISTS idx_knowledge_articles_tenant_category ON knowledge_articles (tenant_id, category);

-- ---------------------------------------------------------------------
--  2. Customer memory
-- ---------------------------------------------------------------------
ALTER TABLE tenants
    ADD COLUMN IF NOT EXISTS memory_retention_days INT NOT NULL DEFAULT 365 CHECK (memory_retention_days > 0);

CREATE TABLE IF NOT EXISTS customer_memories (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES tenants(id),
    customer_id      UUID NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    kind             TEXT NOT NULL CHECK (kind IN ('call_summary', 'note')),
    content          TEXT NOT NULL,
    source_key       TEXT NOT NULL,          -- 'call:<call id>' | 'note:<uuid>': a replay never duplicates
    embedding        vector(384),            -- NULL when the embedding service was down: found by date only
    embedding_model  TEXT,
    occurred_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, source_key)
);
-- One customer has few memories, so this index is enough; no vector index is needed.
CREATE INDEX IF NOT EXISTS idx_customer_memories_customer
    ON customer_memories (tenant_id, customer_id, occurred_at DESC);

-- ---------------------------------------------------------------------
--  3. Inbound e-mail
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS customer_emails (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id          UUID NOT NULL REFERENCES tenants(id),
    customer_id        UUID REFERENCES customers(id) ON DELETE CASCADE,  -- NULL = sender not recognised
    provider_event_id  TEXT NOT NULL,
    from_email         TEXT NOT NULL,
    subject            TEXT NOT NULL DEFAULT '',
    body_text          TEXT NOT NULL DEFAULT '',
    received_at        TIMESTAMPTZ NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, provider_event_id)
);
CREATE INDEX IF NOT EXISTS idx_customer_emails_customer
    ON customer_emails (tenant_id, customer_id, received_at DESC);

-- Trusted mapping "support mailbox -> tenant" (same idea as store ids).
-- Joined with tenants, so a database without the demo tenants is fine too.
INSERT INTO tenant_integrations (tenant_id, provider, external_account_id)
SELECT tenant.id, 'email', mailbox.address
FROM tenants tenant
JOIN (VALUES
    ('00000000-0000-0000-0000-000000000001'::uuid, 'support@acme.example'),
    ('00000000-0000-0000-0000-000000000002'::uuid, 'support@globex.example')
) AS mailbox (tenant_id, address) ON mailbox.tenant_id = tenant.id
ON CONFLICT (provider, external_account_id) DO NOTHING;

-- ---------------------------------------------------------------------
--  4. Tool permissions (fail closed: no row = not allowed)
-- ---------------------------------------------------------------------
INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed)
SELECT tenant.id, tool.tool_name, true
FROM tenants tenant
CROSS JOIN (VALUES
    ('get_company_context'),
    ('search_policies'),
    ('get_order_history'),
    ('get_customer_memory'),
    ('get_email_context'),
    ('send_email')
) AS tool (tool_name)
WHERE tenant.id IN ('00000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-000000000002')
ON CONFLICT (tenant_id, tool_name) DO NOTHING;

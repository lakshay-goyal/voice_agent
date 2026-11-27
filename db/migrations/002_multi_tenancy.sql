-- =====================================================================
--  002 - Multi-tenancy foundation
--
--  The architecture is MULTI-TENANT: many companies share one platform.
--  This migration:
--    1. creates tenants + how we recognise them (API keys, phone numbers,
--       provider accounts)
--    2. adds tenant_id to EVERY table (existing rows -> tenant "acme")
--    3. adds consent / timezone to customers (dispatcher eligibility)
--    4. adds idempotency + campaign columns to call_jobs
--  Later migrations (003+) belong to single features.
-- =====================================================================


-- ---------------------------------------------------------------------
--  1. Tenants - one row per company using the platform
-- ---------------------------------------------------------------------
CREATE TABLE tenants (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug                  TEXT NOT NULL UNIQUE,            -- short name, e.g. 'acme'
    name                  TEXT NOT NULL,
    status                TEXT NOT NULL DEFAULT 'active',  -- 'active' | 'suspended'
    timezone              TEXT NOT NULL DEFAULT 'UTC',     -- default for customers without one
    -- dispatcher eligibility (RELIABILITY: "enforce consent, quotas, tenant scope")
    calling_hours_start   SMALLINT NOT NULL DEFAULT 0,     -- local hour (0-23) calls may start
    calling_hours_end     SMALLINT NOT NULL DEFAULT 24,    -- local hour calls must stop
    daily_call_quota      INT NOT NULL DEFAULT 1000,       -- max outbound dials per day
    max_concurrent_calls  INT NOT NULL DEFAULT 10,         -- max live outbound calls at once
    -- retention controls (audit + artifacts)
    audit_retention_days     INT NOT NULL DEFAULT 365,
    artifact_retention_days  INT NOT NULL DEFAULT 90,
    -- where alerts / billing mails go
    billing_email         TEXT,
    alert_email           TEXT,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO tenants (id, slug, name, billing_email, alert_email) VALUES
    ('00000000-0000-0000-0000-000000000001', 'acme',   'Acme Retail',        'billing@acme.example',   'ops@acme.example'),
    ('00000000-0000-0000-0000-000000000002', 'globex', 'Globex Electronics', 'billing@globex.example', 'ops@globex.example');


-- ---------------------------------------------------------------------
--  2. Tenant API keys - how a tenant's dashboard / backend authenticates.
--     We store only a SHA-256 hash, never the key itself.
--     Demo keys (development only!): 'acme-dev-key', 'globex-dev-key'
-- ---------------------------------------------------------------------
CREATE TABLE tenant_api_keys (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   UUID NOT NULL REFERENCES tenants(id),
    key_hash    TEXT NOT NULL UNIQUE,                      -- encode(sha256(key), 'hex')
    label       TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at  TIMESTAMPTZ
);

INSERT INTO tenant_api_keys (tenant_id, key_hash, label) VALUES
    ('00000000-0000-0000-0000-000000000001', encode(sha256('acme-dev-key'::bytea), 'hex'),   'development key'),
    ('00000000-0000-0000-0000-000000000002', encode(sha256('globex-dev-key'::bytea), 'hex'), 'development key');


-- ---------------------------------------------------------------------
--  3. Tenant phone numbers - the TRUSTED mapping "number -> tenant".
--     Inbound calls: the number the customer dialled tells us the tenant.
--     Outbound calls: the tenant's caller id / provider phone number id.
--     (LIVE note: "Resolve tenant from trusted number / call mapping")
-- ---------------------------------------------------------------------
CREATE TABLE tenant_phone_numbers (
    id                       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id                UUID NOT NULL REFERENCES tenants(id),
    phone_number             TEXT NOT NULL UNIQUE,         -- E.164
    provider_phone_number_id TEXT UNIQUE,                  -- Vapi phoneNumberId
    purpose                  TEXT NOT NULL DEFAULT 'both', -- 'inbound' | 'outbound' | 'both'
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO tenant_phone_numbers (tenant_id, phone_number, provider_phone_number_id) VALUES
    ('00000000-0000-0000-0000-000000000001', '+15550000001', 'sim-phone-acme'),
    ('00000000-0000-0000-0000-000000000002', '+15550000002', 'sim-phone-globex');


-- ---------------------------------------------------------------------
--  4. Tenant integrations - TRUSTED mapping "provider account -> tenant"
--     for commerce and payment webhooks (e.g. store id 'acme-store').
-- ---------------------------------------------------------------------
CREATE TABLE tenant_integrations (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            UUID NOT NULL REFERENCES tenants(id),
    provider             TEXT NOT NULL,                    -- 'commerce' | 'payment'
    external_account_id  TEXT NOT NULL,                    -- store id / payment account id
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (provider, external_account_id)
);

INSERT INTO tenant_integrations (tenant_id, provider, external_account_id) VALUES
    ('00000000-0000-0000-0000-000000000001', 'commerce', 'acme-store'),
    ('00000000-0000-0000-0000-000000000002', 'commerce', 'globex-store'),
    ('00000000-0000-0000-0000-000000000001', 'payment',  'acct_acme'),
    ('00000000-0000-0000-0000-000000000002', 'payment',  'acct_globex');


-- ---------------------------------------------------------------------
--  5. tenant_id on every business table. Old rows belong to "acme".
-- ---------------------------------------------------------------------
DO $$
DECLARE
    table_name TEXT;
BEGIN
    FOREACH table_name IN ARRAY ARRAY[
        'customers', 'agent_configs', 'knowledge_articles', 'call_jobs', 'calls',
        'call_messages', 'tool_invocations', 'support_tickets', 'audit_log',
        'usage_records', 'notifications'
    ]
    LOOP
        EXECUTE format('ALTER TABLE %I ADD COLUMN tenant_id UUID REFERENCES tenants(id)', table_name);
        EXECUTE format('UPDATE %I SET tenant_id = %L', table_name, '00000000-0000-0000-0000-000000000001');
        EXECUTE format('ALTER TABLE %I ALTER COLUMN tenant_id SET NOT NULL', table_name);
        EXECUTE format('CREATE INDEX %I ON %I (tenant_id)', 'idx_' || table_name || '_tenant', table_name);
    END LOOP;
END $$;

-- Infrastructure tables: the tenant may be unknown (e.g. a rejected webhook,
-- or an event too broken to parse), so tenant_id is allowed to be NULL here.
ALTER TABLE inbox_events       ADD COLUMN tenant_id UUID REFERENCES tenants(id);
ALTER TABLE outbox_events      ADD COLUMN tenant_id UUID REFERENCES tenants(id);
ALTER TABLE dead_letter_events ADD COLUMN tenant_id UUID REFERENCES tenants(id);
ALTER TABLE processed_events   ADD COLUMN tenant_id UUID REFERENCES tenants(id);
UPDATE inbox_events       SET tenant_id = '00000000-0000-0000-0000-000000000001';
UPDATE outbox_events      SET tenant_id = '00000000-0000-0000-0000-000000000001';
UPDATE dead_letter_events SET tenant_id = '00000000-0000-0000-0000-000000000001';


-- ---------------------------------------------------------------------
--  6. Uniqueness is now PER TENANT (two tenants may share a customer phone)
-- ---------------------------------------------------------------------
ALTER TABLE customers     DROP CONSTRAINT customers_phone_number_key;
ALTER TABLE customers     ADD CONSTRAINT customers_tenant_phone_key UNIQUE (tenant_id, phone_number);
ALTER TABLE agent_configs DROP CONSTRAINT agent_configs_name_key;
ALTER TABLE agent_configs ADD CONSTRAINT agent_configs_tenant_name_key UNIQUE (tenant_id, name);


-- ---------------------------------------------------------------------
--  7. Customers: consent + timezone (dispatcher eligibility checks)
-- ---------------------------------------------------------------------
ALTER TABLE customers ADD COLUMN do_not_call    BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE customers ADD COLUMN consent_status TEXT NOT NULL DEFAULT 'granted';  -- 'granted' | 'revoked' | 'unknown'
ALTER TABLE customers ADD COLUMN timezone       TEXT;                             -- NULL = tenant timezone


-- ---------------------------------------------------------------------
--  8. Call jobs: idempotency key (never two jobs for one trigger) + campaign
-- ---------------------------------------------------------------------
ALTER TABLE call_jobs ADD COLUMN idempotency_key TEXT;
ALTER TABLE call_jobs ADD COLUMN campaign_id     UUID;   -- FK added by the campaigns migration
CREATE UNIQUE INDEX idx_call_jobs_idempotency
    ON call_jobs (tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL;

ALTER TABLE calls ADD COLUMN tenant_phone_number TEXT;   -- the tenant line used (caller id / dialled number)

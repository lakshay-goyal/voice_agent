-- =====================================================================
--  009 - Human transfer ("Human support - Approved destination")
--
--  The AI agent may hand a caller over to a human. For safety the number
--  we forward to is NEVER taken from the LLM or the webhook body: each
--  tenant keeps a list of APPROVED destinations, and we always pick from it.
--
--    transfer_destinations : approved human support numbers per tenant
--    call_transfers        : one row per transfer attempt in a call
--                            (requested -> forwarded | failed)
-- =====================================================================


-- ---------------------------------------------------------------------
--  1. Approved destinations (one default per tenant is used by the agent)
-- ---------------------------------------------------------------------
CREATE TABLE transfer_destinations (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     UUID NOT NULL REFERENCES tenants(id),
    name          TEXT NOT NULL,                     -- e.g. 'Support desk'
    phone_number  TEXT NOT NULL,                     -- E.164, e.g. '+15559990001'
    is_default    BOOLEAN NOT NULL DEFAULT false,
    active        BOOLEAN NOT NULL DEFAULT true,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, phone_number)
);
CREATE INDEX idx_transfer_destinations_tenant ON transfer_destinations (tenant_id);

-- At most ONE active default destination per tenant.
CREATE UNIQUE INDEX idx_transfer_destinations_one_default
    ON transfer_destinations (tenant_id) WHERE is_default AND active;

INSERT INTO transfer_destinations (tenant_id, name, phone_number, is_default) VALUES
    ('00000000-0000-0000-0000-000000000001', 'Acme support desk',   '+15559990001', true),
    ('00000000-0000-0000-0000-000000000002', 'Globex support desk', '+15559990002', true);


-- ---------------------------------------------------------------------
--  2. Transfers that happened (or were attempted) during calls
-- ---------------------------------------------------------------------
CREATE TABLE call_transfers (
    id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id              UUID NOT NULL REFERENCES tenants(id),
    call_id                UUID NOT NULL REFERENCES calls(id),
    destination_id         UUID REFERENCES transfer_destinations(id),
    destination_number     TEXT NOT NULL,            -- copied, so history survives destination edits
    reason                 TEXT,
    status                 TEXT NOT NULL DEFAULT 'requested',   -- 'requested' | 'forwarded' | 'failed'
    requested_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at           TIMESTAMPTZ,
    -- Idempotency: the same tool call (retried webhook) never creates two transfers.
    provider_tool_call_id  TEXT UNIQUE,
    CHECK (status IN ('requested', 'forwarded', 'failed'))
);
CREATE INDEX idx_call_transfers_tenant ON call_transfers (tenant_id);
CREATE INDEX idx_call_transfers_call ON call_transfers (tenant_id, call_id, requested_at);

-- Only ONE open (requested) transfer per call: the tool call and the later
-- transfer-destination-request webhook share it instead of creating two.
CREATE UNIQUE INDEX idx_call_transfers_one_open
    ON call_transfers (call_id) WHERE status = 'requested';

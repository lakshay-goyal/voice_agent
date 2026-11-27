-- =====================================================================
-- 008 - Billing: rate cards, rated usage, invoices, line items, payments
--
-- Diagram: "Usage Metering -> usage.recorded -> Billing -> Invoice / payment
--           -> Payment provider", all stored in the SAME PostgreSQL.
--
-- Money is stored as NUMERIC (exact), never as float.
-- =====================================================================


-- ---------------------------------------------------------------------
--  1. Rate cards - the price list of each tenant.
--     A new price is a NEW row with a later effective_from, so old usage
--     keeps the price that was valid when it happened.
-- ---------------------------------------------------------------------
CREATE TABLE rate_cards (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id               UUID NOT NULL REFERENCES tenants(id),
    name                    TEXT NOT NULL,
    currency                TEXT NOT NULL DEFAULT 'USD',
    price_per_voice_minute  NUMERIC(12, 6) NOT NULL CHECK (price_per_voice_minute >= 0),
    price_per_tool_call     NUMERIC(12, 6) NOT NULL CHECK (price_per_tool_call >= 0),
    effective_from          TIMESTAMPTZ NOT NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, effective_from)
);

CREATE INDEX idx_rate_cards_tenant_effective ON rate_cards (tenant_id, effective_from DESC);

INSERT INTO rate_cards (id, tenant_id, name, currency, price_per_voice_minute, price_per_tool_call, effective_from) VALUES
    ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-000000000001',
     'acme standard', 'USD', 0.05, 0.001, '2020-01-01T00:00:00Z'),
    ('00000000-0000-0000-0000-0000000000a2', '00000000-0000-0000-0000-000000000002',
     'globex standard', 'USD', 0.04, 0.002, '2020-01-01T00:00:00Z');


-- ---------------------------------------------------------------------
--  2. usage_records become "rated": which price list, unit and currency.
--     (source_key stays UNIQUE from 001 -> a call is never counted twice.)
-- ---------------------------------------------------------------------
ALTER TABLE usage_records ADD COLUMN rate_card_id UUID REFERENCES rate_cards(id);   -- NULL = settings fallback
ALTER TABLE usage_records ADD COLUMN currency     TEXT NOT NULL DEFAULT 'USD';
ALTER TABLE usage_records ADD COLUMN unit         TEXT;                             -- 'second' | 'call'

CREATE INDEX idx_usage_records_tenant_recorded ON usage_records (tenant_id, recorded_at);


-- ---------------------------------------------------------------------
--  3. Invoices - one per tenant per monthly period (UTC).
--     status: open -> finalized -> paid | payment_failed
--
--     Only ONE OPEN invoice per (tenant, period) - a PARTIAL unique index.
--     WHY partial: a forced close finalizes the current month early; usage
--     that arrives afterwards must go to a NEW open invoice for the same
--     period instead of being added to an invoice that was already charged.
-- ---------------------------------------------------------------------
CREATE TABLE invoices (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      UUID NOT NULL REFERENCES tenants(id),
    period_start   TIMESTAMPTZ NOT NULL,
    period_end     TIMESTAMPTZ NOT NULL,                     -- exclusive
    status         TEXT NOT NULL DEFAULT 'open'
                   CHECK (status IN ('open', 'finalized', 'paid', 'payment_failed')),
    subtotal       NUMERIC(14, 6) NOT NULL DEFAULT 0,        -- sum of line amounts (running while open)
    total_amount   NUMERIC(14, 2),                           -- rounded to cents when finalized
    line_count     INT NOT NULL DEFAULT 0,
    currency       TEXT NOT NULL DEFAULT 'USD',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    finalized_at   TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_invoices_one_open_per_period ON invoices (tenant_id, period_start) WHERE status = 'open';
CREATE INDEX idx_invoices_tenant_period ON invoices (tenant_id, period_start DESC);
CREATE INDEX idx_invoices_open_period_end ON invoices (period_end) WHERE status = 'open';


-- ---------------------------------------------------------------------
--  4. Billing line items - one per rated usage record.
--     UNIQUE (tenant_id, source_key): the same usage is never billed twice,
--     even if usage.recorded is delivered twice.
-- ---------------------------------------------------------------------
CREATE TABLE billing_line_items (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES tenants(id),
    invoice_id       UUID NOT NULL REFERENCES invoices(id),
    usage_record_id  BIGINT REFERENCES usage_records(id),
    source_key       TEXT NOT NULL,
    usage_type       TEXT NOT NULL,
    quantity         NUMERIC NOT NULL,
    unit             TEXT,
    unit_cost        NUMERIC NOT NULL,
    amount           NUMERIC(14, 6) NOT NULL,
    currency         TEXT NOT NULL,
    rate_card_id     UUID REFERENCES rate_cards(id),
    call_id          UUID,
    usage_event_id   TEXT,                                    -- the usage.recorded event_id (traceability)
    occurred_at      TIMESTAMPTZ NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, source_key)
);

CREATE INDEX idx_billing_line_items_invoice ON billing_line_items (tenant_id, invoice_id);


-- ---------------------------------------------------------------------
--  5. Payments - one charge attempt per invoice.
--     status: pending -> succeeded | failed   (failed -> succeeded allowed
--     when the provider later reports success, e.g. by webhook)
--     idempotency_key = 'invoice:<invoice_id>' is sent to the provider, so a
--     retried charge (reconcile job) can never charge the customer twice.
-- ---------------------------------------------------------------------
CREATE TABLE payments (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id            UUID NOT NULL REFERENCES tenants(id),
    invoice_id           UUID NOT NULL REFERENCES invoices(id),
    amount               NUMERIC(14, 2) NOT NULL,
    currency             TEXT NOT NULL,
    status               TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'succeeded', 'failed')),
    idempotency_key      TEXT NOT NULL UNIQUE,
    provider_payment_id  TEXT,
    error                TEXT,
    attempt_count        INT NOT NULL DEFAULT 0,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_payments_tenant_created ON payments (tenant_id, created_at DESC);
CREATE INDEX idx_payments_tenant_invoice ON payments (tenant_id, invoice_id);
CREATE INDEX idx_payments_pending ON payments (created_at) WHERE status = 'pending';
CREATE UNIQUE INDEX uq_payments_tenant_provider_id ON payments (tenant_id, provider_payment_id)
    WHERE provider_payment_id IS NOT NULL;

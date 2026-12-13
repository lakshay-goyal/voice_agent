-- =====================================================================
--  001 - Initial schema for the Voice Agent system
--  Every service shares ONE PostgreSQL database (see architecture).
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;   -- gives us gen_random_uuid()


-- ---------------------------------------------------------------------
--  1. Customers - the people our agent talks to
-- ---------------------------------------------------------------------
CREATE TABLE customers (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    full_name    TEXT NOT NULL,
    phone_number TEXT NOT NULL UNIQUE,          -- E.164 format, e.g. +15551234567
    email        TEXT,
    notes        TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- ---------------------------------------------------------------------
--  2. Agent configurations - prompt / voice / tools for the AI agent
-- ---------------------------------------------------------------------
CREATE TABLE agent_configs (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name           TEXT NOT NULL UNIQUE,
    system_prompt  TEXT NOT NULL,
    first_message  TEXT NOT NULL,
    voice_id       TEXT NOT NULL DEFAULT 'jennifer',
    llm_model      TEXT NOT NULL DEFAULT 'gpt-4o-mini',
    enabled_tools  JSONB NOT NULL DEFAULT '[]'::jsonb,   -- list of tool names
    is_default     BOOLEAN NOT NULL DEFAULT false,       -- used for inbound calls
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- ---------------------------------------------------------------------
--  3. Knowledge base - articles the agent can search (simple RAG)
--     Uses Postgres full text search (tsvector), no extra service needed.
-- ---------------------------------------------------------------------
CREATE TABLE knowledge_articles (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title       TEXT NOT NULL,
    content     TEXT NOT NULL,
    search_text TSVECTOR GENERATED ALWAYS AS (
                    to_tsvector('english', title || ' ' || content)
                ) STORED,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_knowledge_search ON knowledge_articles USING GIN (search_text);


-- ---------------------------------------------------------------------
--  4. Call jobs - outbound calls waiting to be dialed (the "queue")
--     status: pending -> claimed -> dialed | failed
-- ---------------------------------------------------------------------
CREATE TABLE call_jobs (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_id      UUID NOT NULL REFERENCES customers(id),
    agent_config_id  UUID REFERENCES agent_configs(id),
    reason           TEXT NOT NULL,                 -- why are we calling?
    scheduled_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    status           TEXT NOT NULL DEFAULT 'pending',
    attempts         INT  NOT NULL DEFAULT 0,
    last_error       TEXT,
    claimed_at       TIMESTAMPTZ,
    call_id          UUID,                          -- set once dialed
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_call_jobs_due ON call_jobs (status, scheduled_at);


-- ---------------------------------------------------------------------
--  5. Calls - one row per phone call (inbound or outbound)
--     status: queued -> ringing -> in_progress -> ended -> finalized
--             (or failed)
-- ---------------------------------------------------------------------
CREATE TABLE calls (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_call_id  TEXT UNIQUE,                  -- id given by Vapi / simulator
    customer_id       UUID REFERENCES customers(id),
    agent_config_id   UUID REFERENCES agent_configs(id),
    call_job_id       UUID REFERENCES call_jobs(id),
    direction         TEXT NOT NULL,                -- 'inbound' | 'outbound'
    status            TEXT NOT NULL DEFAULT 'queued',
    customer_phone    TEXT,
    started_at        TIMESTAMPTZ,
    ended_at          TIMESTAMPTZ,
    duration_seconds  INT,
    ended_reason      TEXT,
    summary           TEXT,
    transcript        TEXT,
    recording_url     TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_calls_customer ON calls (customer_id, created_at DESC);


-- ---------------------------------------------------------------------
--  6. Call messages - every line of the conversation (call history)
-- ---------------------------------------------------------------------
CREATE TABLE call_messages (
    id          BIGSERIAL PRIMARY KEY,
    call_id     UUID NOT NULL REFERENCES calls(id),
    position    INT  NOT NULL,                      -- order inside the call
    role        TEXT NOT NULL,                      -- 'assistant' | 'user' | 'tool'
    content     TEXT NOT NULL,
    spoken_at   TIMESTAMPTZ,
    UNIQUE (call_id, position)
);


-- ---------------------------------------------------------------------
--  7. Tool invocations - every tool the agent used during a call
--     status: requested -> succeeded | failed
-- ---------------------------------------------------------------------
CREATE TABLE tool_invocations (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    call_id          UUID REFERENCES calls(id),
    provider_tool_call_id TEXT NOT NULL UNIQUE,     -- idempotency key from Vapi
    tool_name        TEXT NOT NULL,
    arguments        JSONB NOT NULL DEFAULT '{}'::jsonb,
    result           JSONB,
    status           TEXT NOT NULL DEFAULT 'requested',
    error_message    TEXT,
    started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at      TIMESTAMPTZ
);


-- ---------------------------------------------------------------------
--  8. Support tickets - created by the agent when it cannot fix things live
-- ---------------------------------------------------------------------
CREATE TABLE support_tickets (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    call_id      UUID REFERENCES calls(id),
    customer_id  UUID REFERENCES customers(id),
    subject      TEXT NOT NULL,
    description  TEXT NOT NULL,
    priority     TEXT NOT NULL DEFAULT 'normal',
    status       TEXT NOT NULL DEFAULT 'open',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- ---------------------------------------------------------------------
--  9. Inbox - raw webhooks we received (deduplicated, secrets redacted)
-- ---------------------------------------------------------------------
CREATE TABLE inbox_events (
    id                 BIGSERIAL PRIMARY KEY,
    provider           TEXT NOT NULL,               -- 'vapi'
    provider_event_key TEXT NOT NULL,               -- unique key for dedupe
    message_type       TEXT NOT NULL,
    raw_payload        JSONB NOT NULL,
    received_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (provider, provider_event_key)
);


-- ---------------------------------------------------------------------
-- 10. Outbox - domain events waiting to be published to Redis Streams
--     Written in the SAME transaction as the business change.
-- ---------------------------------------------------------------------
CREATE TABLE outbox_events (
    event_id      UUID PRIMARY KEY,
    event_type    TEXT NOT NULL,
    envelope      JSONB NOT NULL,                   -- full DomainEvent as JSON
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at  TIMESTAMPTZ,
    attempts      INT NOT NULL DEFAULT 0,
    last_error    TEXT
);
CREATE INDEX idx_outbox_unpublished ON outbox_events (created_at) WHERE published_at IS NULL;


-- ---------------------------------------------------------------------
-- 11. Processed events - makes every consumer idempotent
--     (a consumer never handles the same event twice)
-- ---------------------------------------------------------------------
CREATE TABLE processed_events (
    consumer_name TEXT NOT NULL,
    event_id      UUID NOT NULL,
    processed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (consumer_name, event_id)
);


-- ---------------------------------------------------------------------
-- 12. Dead letters - events a consumer failed to handle after retries
-- ---------------------------------------------------------------------
CREATE TABLE dead_letter_events (
    id             BIGSERIAL PRIMARY KEY,
    consumer_name  TEXT NOT NULL,
    event_id       UUID,
    event_type     TEXT,
    envelope       JSONB NOT NULL,
    error_message  TEXT NOT NULL,
    failed_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    replayed_at    TIMESTAMPTZ
);


-- ---------------------------------------------------------------------
-- 13. Audit log - every accepted domain event (PII masked)
-- ---------------------------------------------------------------------
CREATE TABLE audit_log (
    id              BIGSERIAL PRIMARY KEY,
    event_id        UUID NOT NULL UNIQUE,
    event_type      TEXT NOT NULL,
    call_id         UUID,
    correlation_id  UUID,
    source_service  TEXT NOT NULL,
    payload         JSONB NOT NULL,
    occurred_at     TIMESTAMPTZ NOT NULL,
    recorded_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_audit_call ON audit_log (call_id, occurred_at);


-- ---------------------------------------------------------------------
-- 14. Usage records - billable units (voice seconds, tool calls)
--     UNIQUE source_key means we never count the same thing twice.
-- ---------------------------------------------------------------------
CREATE TABLE usage_records (
    id          BIGSERIAL PRIMARY KEY,
    call_id     UUID REFERENCES calls(id),
    usage_type  TEXT NOT NULL,                      -- 'voice_seconds' | 'tool_call'
    quantity    NUMERIC NOT NULL,
    unit_cost   NUMERIC NOT NULL,
    total_cost  NUMERIC NOT NULL,
    source_key  TEXT NOT NULL UNIQUE,               -- e.g. 'voice:<call_id>'
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- ---------------------------------------------------------------------
-- 15. Notifications - e-mails / SMS we sent (or tried to send)
--     status: pending -> sent | failed
-- ---------------------------------------------------------------------
CREATE TABLE notifications (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_event_id UUID NOT NULL UNIQUE,
    call_id        UUID,
    channel        TEXT NOT NULL,                   -- 'email' | 'sms'
    recipient      TEXT NOT NULL,
    subject        TEXT NOT NULL,
    body           TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'pending',
    attempts       INT  NOT NULL DEFAULT 0,
    error_message  TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at        TIMESTAMPTZ
);

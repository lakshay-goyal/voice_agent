-- =====================================================================
--  003 - Agent configuration versions + campaigns
--
--  Diagram boxes: "Agent Configuration - Prompts / tools / voice" and
--  "Business dashboard / Campaigns / tenant admin".
--
--  1. agent_configs get a version number. Every saved change creates a
--     full snapshot in agent_config_versions, so we can always answer
--     "which prompt did the agent use last Tuesday?".
--  2. Each tenant has AT MOST ONE default (active) config. A partial
--     unique index makes the database enforce it, even under races.
--  3. campaigns + campaign_audience: a business creates a campaign for a
--     list of customers; the workflow engine turns it into call jobs.
-- =====================================================================


-- ---------------------------------------------------------------------
--  1. Versioning for agent configs
-- ---------------------------------------------------------------------
ALTER TABLE agent_configs ADD COLUMN version INT NOT NULL DEFAULT 1;

CREATE TABLE agent_config_versions (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES tenants(id),
    agent_config_id  UUID NOT NULL REFERENCES agent_configs(id),
    version          INT  NOT NULL,
    -- full snapshot of the config at this version
    name             TEXT NOT NULL,
    system_prompt    TEXT NOT NULL,
    first_message    TEXT NOT NULL,
    voice_id         TEXT NOT NULL,
    llm_model        TEXT NOT NULL,
    enabled_tools    JSONB NOT NULL DEFAULT '[]'::jsonb,
    changed_fields   JSONB NOT NULL DEFAULT '[]'::jsonb,   -- which fields this version changed
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (agent_config_id, version)
);
CREATE INDEX idx_agent_config_versions_tenant ON agent_config_versions (tenant_id);

-- Existing configs become "version 1".
INSERT INTO agent_config_versions (tenant_id, agent_config_id, version, name, system_prompt,
                                   first_message, voice_id, llm_model, enabled_tools, changed_fields)
SELECT tenant_id, id, 1, name, system_prompt, first_message, voice_id, llm_model, enabled_tools,
       '["name", "system_prompt", "first_message", "voice_id", "llm_model", "enabled_tools"]'::jsonb
FROM agent_configs;


-- ---------------------------------------------------------------------
--  2. One default config per tenant
--     Old data could have several defaults: keep only the newest one.
-- ---------------------------------------------------------------------
UPDATE agent_configs
SET is_default = false
WHERE is_default
  AND id NOT IN (
      SELECT DISTINCT ON (tenant_id) id
      FROM agent_configs
      WHERE is_default
      ORDER BY tenant_id, updated_at DESC
  );

CREATE UNIQUE INDEX idx_agent_configs_one_default_per_tenant
    ON agent_configs (tenant_id) WHERE is_default;


-- ---------------------------------------------------------------------
--  3. Campaigns - "call these customers about X, starting at Y"
--     status: created -> launched (workflow engine made the call jobs) -> completed
-- ---------------------------------------------------------------------
CREATE TABLE campaigns (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES tenants(id),
    name             TEXT NOT NULL,
    agent_config_id  UUID REFERENCES agent_configs(id),
    reason           TEXT NOT NULL,                     -- what the agent should call about
    start_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    status           TEXT NOT NULL DEFAULT 'created',   -- 'created' | 'launched' | 'completed'
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    launched_at      TIMESTAMPTZ
);
CREATE INDEX idx_campaigns_tenant ON campaigns (tenant_id, created_at DESC);

-- One row per customer the campaign wants to reach.
-- status: 'pending'   (not processed yet)
--         'scheduled' (workflow engine created call_job_id)
--         'skipped'   (not eligible, e.g. do-not-call)
CREATE TABLE campaign_audience (
    campaign_id   UUID NOT NULL REFERENCES campaigns(id),
    tenant_id     UUID NOT NULL REFERENCES tenants(id),
    customer_id   UUID NOT NULL REFERENCES customers(id),
    call_job_id   UUID REFERENCES call_jobs(id),
    status        TEXT NOT NULL DEFAULT 'pending',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (campaign_id, customer_id)
);
CREATE INDEX idx_campaign_audience_tenant ON campaign_audience (tenant_id);

-- call_jobs.campaign_id was added (without a foreign key) by migration 002.
ALTER TABLE call_jobs
    ADD CONSTRAINT call_jobs_campaign_id_fkey FOREIGN KEY (campaign_id) REFERENCES campaigns(id);
CREATE INDEX idx_call_jobs_campaign ON call_jobs (campaign_id) WHERE campaign_id IS NOT NULL;

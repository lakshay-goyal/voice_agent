-- 018 - model and voice provider per agent config version (G5, S16)
ALTER TABLE agent_configs ADD COLUMN IF NOT EXISTS llm_provider TEXT NOT NULL DEFAULT 'openai';
ALTER TABLE agent_configs ADD COLUMN IF NOT EXISTS voice_provider TEXT NOT NULL DEFAULT 'vapi';
-- NULL identifies history saved before provider selection was stored.
ALTER TABLE agent_config_versions ADD COLUMN IF NOT EXISTS llm_provider TEXT;
ALTER TABLE agent_config_versions ADD COLUMN IF NOT EXISTS voice_provider TEXT;

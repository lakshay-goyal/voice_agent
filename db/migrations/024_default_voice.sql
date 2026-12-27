-- =====================================================================
--  024 - Default voice that Vapi really has
--
--  'jennifer' is not one of Vapi's own voices, so Vapi rejects the assistant
--  and the caller hears nothing. 'Elliot' is a built-in Vapi voice.
--  Other voice providers are left alone: 'jennifer' is a real PlayHT voice.
--
--  agent_config_versions is NOT changed on purpose: it is the history of what
--  was configured, and a history that is edited later is no longer true.
-- =====================================================================
ALTER TABLE agent_configs ALTER COLUMN voice_id SET DEFAULT 'Elliot';

UPDATE agent_configs
SET voice_id = 'Elliot', updated_at = now()
WHERE voice_id = 'jennifer'
  AND COALESCE(voice_provider, 'vapi') = 'vapi';

"""
Built-in agent config used when nobody created a default config yet.

Without it an inbound call would have no assistant and the caller would hear silence.
"""

from shared.voice.assistant_builder import ALL_TOOL_NAMES, DEFAULT_LLM_PROVIDER, DEFAULT_VOICE_PROVIDER

FALLBACK_AGENT_CONFIG = {
    "id": None,
    "name": "Default Support Agent",
    "system_prompt": (
        "You are a friendly and concise customer support agent. "
        "Use the tools to look up the customer, search company policies and help articles, "
        "create support tickets or schedule a callback when needed. "
        "Never guess a company policy: look it up, or say that you do not know."
    ),
    "first_message": "Hello! Thanks for calling. How can I help you today?",
    "voice_id": "Elliot",
    "llm_provider": DEFAULT_LLM_PROVIDER,
    "voice_provider": DEFAULT_VOICE_PROVIDER,
    "llm_model": "gpt-4o-mini",
    "enabled_tools": list(ALL_TOOL_NAMES),
    "is_default": True,
}

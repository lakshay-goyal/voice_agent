"""
FACTORY: the only place that decides which voice provider we use.

Change VOICE_PROVIDER in .env ("simulator" or "vapi") to switch.
"""

from shared.config import Settings
from services.call_dispatcher.voice_providers.base import VoiceProvider
from services.call_dispatcher.voice_providers.simulator_provider import SimulatorVoiceProvider
from services.call_dispatcher.voice_providers.vapi_provider import VapiVoiceProvider


def create_voice_provider(settings: Settings) -> VoiceProvider:
    if settings.voice_provider == "simulator":
        return SimulatorVoiceProvider(simulator_url=settings.simulator_url)

    if settings.voice_provider == "vapi":
        return VapiVoiceProvider(
            base_url=settings.vapi_base_url,
            api_key=settings.vapi_api_key,
            default_phone_number_id=settings.vapi_phone_number_id,
        )

    raise ValueError(f"Unknown voice provider: {settings.voice_provider!r} (use 'simulator' or 'vapi')")

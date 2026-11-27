"""
Fake call recordings - the simulator's stand-in for Vapi's recording storage.

Real Vapi puts a `recordingUrl` in the end-of-call report; the call lifecycle
worker downloads it and keeps its own copy in Cloud Storage. To exercise that
path locally, the simulator serves a SMALL but REAL WAV file for every call it
knows: GET /recordings/<provider_call_id>.wav.

The audio is generated with the standard library `wave` module (no files on
disk): 1.5 seconds, 8 kHz, mono, 16-bit, a quiet 440 Hz tone. It is fully
deterministic, so the same call always gives the same bytes.
"""

import io
import math
import os
import struct
import wave

# Other containers reach the simulator by its compose service name.
RECORDING_BASE_URL = os.getenv("SIMULATOR_RECORDING_BASE_URL", "http://voice-simulator:8100")

RECORDING_SAMPLE_RATE = 8000        # telephone quality
RECORDING_SECONDS = 1.5
RECORDING_TONE_HZ = 440.0
RECORDING_AMPLITUDE = 3000          # out of 32767: quiet
WAV_CONTENT_TYPE = "audio/wav"


def recording_url_for(provider_call_id: str) -> str:
    """The URL we put in the end-of-call report."""
    return f"{RECORDING_BASE_URL}/recordings/{provider_call_id}.wav"


def build_recording_wav() -> bytes:
    """A short mono 16-bit tone as WAV bytes (same output every time)."""
    frame_count = int(RECORDING_SAMPLE_RATE * RECORDING_SECONDS)
    samples = bytearray()
    for frame_index in range(frame_count):
        angle = 2 * math.pi * RECORDING_TONE_HZ * frame_index / RECORDING_SAMPLE_RATE
        samples.extend(struct.pack("<h", int(RECORDING_AMPLITUDE * math.sin(angle))))

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)       # 16-bit
        wav_file.setframerate(RECORDING_SAMPLE_RATE)
        wav_file.writeframes(bytes(samples))
    return buffer.getvalue()


# Every recording is the same tone, so build it once at import time.
RECORDING_WAV_BYTES = build_recording_wav()

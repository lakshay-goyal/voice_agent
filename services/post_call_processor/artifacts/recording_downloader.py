"""
RecordingDownloader - fetches a call recording from the voice provider so we can keep our own copy.

WHY copy it at all: Vapi's `recordingUrl` points at THEIR storage. Those links can
expire, can be deleted by the provider, and are outside our tenant-scoped retention
rules. Keeping the bytes in our Cloud Storage (tenants/<t>/calls/<id>/recording.wav)
means the recording lives exactly as long as our retention policy says.

WHY so careful: the URL arrives inside a webhook, i.e. from the OUTSIDE world.
Blindly downloading any URL would let an attacker make our server fetch internal
addresses (SSRF: http://postgres:5432, http://169.254.169.254/ cloud metadata ...).
So before any network call we check (pure function `is_allowed_recording_url`):
    - scheme is http or https
    - no user:password@ part
    - the host is EXACTLY one of `settings.recording_allowed_hosts`
and while downloading:
    - redirects are NOT followed (a redirect could point to a forbidden host)
    - the body is streamed and we stop after `settings.recording_max_bytes`
    - the response must say it is audio (Content-Type audio/*)

Every problem raises RecordingDownloadError with a short `reason` (used as a
metric label); the archiver logs it and simply keeps the provider URL.
"""

from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from shared.config import Settings
from shared.telemetry.logging_setup import get_logger

logger = get_logger(__name__)

ALLOWED_URL_SCHEMES = {"http", "https"}
DEFAULT_AUDIO_CONTENT_TYPE = "audio/wav"

# Short timeouts: the download happens while the call.finalized event is being handled.
CONNECT_TIMEOUT_SECONDS = 3.0
TOTAL_TIMEOUT_SECONDS = 15.0

# Short reasons, used as the `result` metric label (keep the list small).
REASON_NOT_ALLOWED = "url_not_allowed"
REASON_HTTP_STATUS = "bad_status"
REASON_NOT_AUDIO = "not_audio"
REASON_TOO_LARGE = "too_large"
REASON_EMPTY = "empty"
REASON_NETWORK = "network_error"


class RecordingDownloadError(Exception):
    """The recording could not be downloaded. `reason` is one of the REASON_* constants."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class DownloadedRecording:
    """Pair downloaded recording bytes with their media type for storage."""

    data: bytes
    content_type: str


# ----------------------------------------------------------------------
# Pure checks (no network) - unit tested in tests/test_post_call_recordings.py
# ----------------------------------------------------------------------
def parse_allowed_hosts(allowed_hosts_text: str) -> set[str]:
    """'voice-simulator, Localhost' -> {'voice-simulator', 'localhost'} (empty entries dropped)."""
    hosts = set()
    for host in allowed_hosts_text.split(","):
        cleaned_host = host.strip().lower()
        if cleaned_host:
            hosts.add(cleaned_host)
    return hosts


def is_allowed_recording_url(url: str | None, allowed_hosts: set[str]) -> bool:
    """True only for http(s) URLs whose host is exactly one of the allowed hosts (SSRF protection)."""
    if not url:
        return False
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname  # lower-cased by urlsplit, without port and brackets
        parts.port  # raises ValueError for a broken port like ':abc'
    except ValueError:
        return False

    if parts.scheme.lower() not in ALLOWED_URL_SCHEMES:
        return False
    if parts.username is not None or parts.password is not None:
        return False  # "http://allowed-host@evil-host/" tricks
    if not host:
        return False
    return host in allowed_hosts


def is_audio_content_type(content_type: str | None) -> bool:
    """'audio/wav; charset=binary' -> True, 'text/html' -> False."""
    return clean_content_type(content_type).startswith("audio/")


def clean_content_type(content_type: str | None) -> str:
    """Drop parameters and spaces: 'Audio/WAV; x=y' -> 'audio/wav'."""
    if not content_type:
        return ""
    return content_type.split(";", 1)[0].strip().lower()


# ----------------------------------------------------------------------
# The downloader
# ----------------------------------------------------------------------
class RecordingDownloader:
    """Downloads one recording with the checks above. `transport` lets tests fake the network."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.allowed_hosts = parse_allowed_hosts(settings.recording_allowed_hosts)
        self.max_bytes = settings.recording_max_bytes
        self.transport = transport

    async def download(self, url: str) -> DownloadedRecording:
        if not is_allowed_recording_url(url, self.allowed_hosts):
            raise RecordingDownloadError(REASON_NOT_ALLOWED, "recording URL is not on the allow list")

        timeout = httpx.Timeout(TOTAL_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS)
        try:
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False, transport=self.transport
            ) as client:
                async with client.stream("GET", url) as response:
                    return await self._read_response(response)
        except httpx.HTTPError as error:
            raise RecordingDownloadError(
                REASON_NETWORK, f"download failed: {type(error).__name__}"
            ) from error

    async def _read_response(self, response: httpx.Response) -> DownloadedRecording:
        if response.status_code != 200:
            raise RecordingDownloadError(REASON_HTTP_STATUS, f"provider answered HTTP {response.status_code}")

        content_type = clean_content_type(response.headers.get("content-type"))
        if not is_audio_content_type(content_type):
            raise RecordingDownloadError(
                REASON_NOT_AUDIO, f"content type {content_type or 'missing'} is not audio"
            )

        declared_length = response.headers.get("content-length")
        if declared_length and declared_length.isdigit() and int(declared_length) > self.max_bytes:
            raise RecordingDownloadError(REASON_TOO_LARGE, "recording is larger than RECORDING_MAX_BYTES")

        # Stream and count: the Content-Length header can lie (or be missing).
        received = bytearray()
        async for chunk in response.aiter_bytes():
            received.extend(chunk)
            if len(received) > self.max_bytes:
                raise RecordingDownloadError(REASON_TOO_LARGE, "recording is larger than RECORDING_MAX_BYTES")

        if not received:
            raise RecordingDownloadError(REASON_EMPTY, "recording is empty")
        return DownloadedRecording(
            data=bytes(received), content_type=content_type or DEFAULT_AUDIO_CONTENT_TYPE
        )

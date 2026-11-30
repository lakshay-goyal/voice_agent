"""Tests for copying call recordings into storage: SSRF allow list, size cap, content type, simulator WAV."""

import asyncio
import io
import wave

import httpx
import pytest

from services.post_call_processor.artifacts.archiver import recording_storage_key
from services.post_call_processor.artifacts.recording_downloader import (
    REASON_HTTP_STATUS,
    REASON_NOT_ALLOWED,
    REASON_NOT_AUDIO,
    REASON_TOO_LARGE,
    RecordingDownloader,
    RecordingDownloadError,
    clean_content_type,
    is_allowed_recording_url,
    is_audio_content_type,
    parse_allowed_hosts,
)
from services.voice_simulator.recordings import build_recording_wav, recording_url_for
from shared.config import Settings

ALLOWED = parse_allowed_hosts("voice-simulator, LocalHost ,,storage.vapi.ai")


def test_parse_allowed_hosts_lowercases_and_drops_empty_entries():
    assert ALLOWED == {"voice-simulator", "localhost", "storage.vapi.ai"}


def test_allowed_urls():
    assert is_allowed_recording_url("http://voice-simulator:8100/recordings/sim-1.wav", ALLOWED)
    assert is_allowed_recording_url("https://storage.vapi.ai/abc.wav", ALLOWED)
    assert is_allowed_recording_url("HTTPS://STORAGE.VAPI.AI/abc.wav", ALLOWED)


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "ftp://voice-simulator/rec.wav",                          # wrong scheme
        "file:///etc/passwd",
        "http://postgres:5432/",                                   # internal host, not allowed
        "http://169.254.169.254/latest/meta-data/",                # cloud metadata
        "http://storage.vapi.ai.evil.com/rec.wav",                 # suffix trick
        "http://evil.com/storage.vapi.ai/rec.wav",
        "http://storage.vapi.ai@evil.com/rec.wav",                 # userinfo trick
        "http://user:pw@storage.vapi.ai/rec.wav",
        "http://voice-simulator:abc/rec.wav",                      # broken port
        "not a url",
    ],
)
def test_forbidden_urls(url):
    assert is_allowed_recording_url(url, ALLOWED) is False


def test_content_type_checks():
    assert is_audio_content_type("audio/wav")
    assert is_audio_content_type("Audio/X-WAV; charset=binary")
    assert not is_audio_content_type("text/html")
    assert not is_audio_content_type(None)
    assert clean_content_type("Audio/WAV; x=y") == "audio/wav"


def test_recording_key_is_tenant_scoped():
    assert recording_storage_key("t1", "c1") == "tenants/t1/calls/c1/recording.wav"


def test_simulator_wav_is_valid_and_deterministic():
    data = build_recording_wav()
    assert data == build_recording_wav()
    with wave.open(io.BytesIO(data)) as wav_file:
        assert wav_file.getnchannels() == 1
        assert wav_file.getframerate() == 8000
        assert 1.0 <= wav_file.getnframes() / wav_file.getframerate() <= 2.0
    assert recording_url_for("sim-1") == "http://voice-simulator:8100/recordings/sim-1.wav"


# ----- the downloader against a fake network (httpx.MockTransport) -----

def make_downloader(handler, max_bytes: int = 1000) -> RecordingDownloader:
    settings = Settings(recording_allowed_hosts="voice-simulator", recording_max_bytes=max_bytes)
    return RecordingDownloader(settings, transport=httpx.MockTransport(handler))


def download(downloader: RecordingDownloader, url: str = "http://voice-simulator:8100/recordings/sim-1.wav"):
    return asyncio.run(downloader.download(url))


def test_download_success():
    downloader = make_downloader(lambda request: httpx.Response(200, content=b"RIFF1234", headers={"content-type": "audio/wav"}))
    recording = download(downloader)
    assert recording.data == b"RIFF1234"
    assert recording.content_type == "audio/wav"


def expect_failure(downloader: RecordingDownloader, reason: str, url: str | None = None) -> None:
    with pytest.raises(RecordingDownloadError) as error_info:
        if url:
            download(downloader, url)
        else:
            download(downloader)
    assert error_info.value.reason == reason


def test_download_refuses_forbidden_host_without_network_call():
    def handler(request):
        raise AssertionError("must not be called")
    expect_failure(make_downloader(handler), REASON_NOT_ALLOWED, "http://postgres:5432/x.wav")


def test_download_rejects_non_audio_and_bad_status():
    expect_failure(make_downloader(lambda request: httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"})),
                   REASON_NOT_AUDIO)
    expect_failure(make_downloader(lambda request: httpx.Response(404)), REASON_HTTP_STATUS)


def test_download_does_not_follow_redirects():
    redirect = httpx.Response(302, headers={"location": "http://postgres:5432/"})
    expect_failure(make_downloader(lambda request: redirect), REASON_HTTP_STATUS)


def test_download_enforces_size_cap():
    big_body = b"x" * 2000
    expect_failure(make_downloader(lambda request: httpx.Response(200, content=big_body,
                                                                 headers={"content-type": "audio/wav"})),
                   REASON_TOO_LARGE)

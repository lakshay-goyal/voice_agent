"""Upload and artifact reference boundaries, including independent failures; no Docker."""

import asyncio
import os
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from services.post_call_processor.artifacts.archiver import CallArtifactArchiver
from services.post_call_processor.artifacts.recording_downloader import (
    DownloadedRecording,
    RecordingDownloadError,
)
from services.post_call_processor.metrics import POST_CALL_ARTIFACTS, POST_CALL_RECORDING_DOWNLOADS
from shared.events import DomainEvent
from shared.storage.local_provider import LocalStorageProvider


class FakeConnection:
    def __init__(self, inserted):
        self.inserted = inserted
        self.events = []

    async def fetchval(self, sql, *args):
        return self.inserted

    async def execute(self, sql, *args):
        self.events.append(args[3])


class BrokenStorage:
    async def put_object(self, *args):
        raise OSError("storage unavailable")


class FakeRecordingDownloader:
    def __init__(self, error=None):
        self.error = error

    async def download(self, url):
        if self.error:
            raise self.error
        return DownloadedRecording(b"RIFF1234", "audio/wav")


def test_tp03_transcript_upload_and_only_new_reference_emits(tmp_path):
    async def scenario():
        archiver = CallArtifactArchiver(LocalStorageProvider(str(tmp_path)), "post-call-processor")
        stored = await archiver.upload_transcript("t", "c", "User: hi", None, None, [])
        assert stored.key == "tenants/t/calls/c/transcript.json"
        assert (tmp_path / stored.key).is_file()
        event = DomainEvent(event_type="post_call.artifacts_requested", tenant_id="t", call_id="c")
        connection = FakeConnection(uuid4())
        assert await archiver.record_artifact(event, connection, "transcript", stored) is True
        assert connection.events[0]["event_type"] == "artifact.stored"
        assert connection.events[0]["payload"]["storage_key"] == stored.key
        connection = FakeConnection(None)
        assert await archiver.record_artifact(event, connection, "transcript", stored) is False
        assert connection.events == []

    asyncio.run(scenario())


def test_tp04_transcript_storage_failure_is_counted():
    metric = POST_CALL_ARTIFACTS.labels("transcript", "storage_error")._value
    before = metric.get()
    result = asyncio.run(
        CallArtifactArchiver(BrokenStorage(), "test").upload_transcript("t", "c", "hi", None, None, [])
    )
    assert result is None
    assert metric.get() == before + 1


def test_tp05_recording_failures_and_absent_url(tmp_path):
    async def scenario():
        metric = POST_CALL_RECORDING_DOWNLOADS.labels("url_not_allowed")._value
        before = metric.get()
        archiver = CallArtifactArchiver(
            LocalStorageProvider(str(tmp_path)),
            "test",
            FakeRecordingDownloader(RecordingDownloadError("url_not_allowed", "blocked")),
        )
        assert await archiver.upload_recording("t", "c", None) is None
        assert metric.get() == before
        assert await archiver.upload_recording("t", "c", "http://blocked/x") is None
        assert metric.get() == before + 1
        metric = POST_CALL_ARTIFACTS.labels("recording", "storage_error")._value
        before = metric.get()
        archiver = CallArtifactArchiver(BrokenStorage(), "test", FakeRecordingDownloader())
        assert await archiver.upload_recording("t", "c", "http://allowed/x") is None
        assert metric.get() == before + 1

    asyncio.run(scenario())

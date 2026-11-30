"""
GcsStorageProvider against fake-gcs-server (the Cloud Storage emulator).

Start the emulator first:
    docker compose --profile emulators up -d fake-gcs

The tests are SKIPPED (not failed) when the emulator or the google-cloud-storage
package is missing, so the normal unit test run needs neither.
"""

import asyncio
import uuid

import httpx
import pytest

from shared.config import Settings
from shared.storage import StorageObjectNotFoundError, build_tenant_key, create_storage_provider

EMULATOR_URL = "http://localhost:4443"

pytest.importorskip("google.cloud.storage", reason="pip install -r requirements-gcp.txt")


def emulator_is_running() -> bool:
    try:
        return httpx.get(f"{EMULATOR_URL}/storage/v1/b", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


pytestmark = pytest.mark.skipif(not emulator_is_running(), reason="fake-gcs emulator is not running on :4443")


def make_storage(bucket_name: str):
    settings = Settings(storage_provider="gcs", storage_bucket=bucket_name, gcs_endpoint_url=EMULATOR_URL)
    return create_storage_provider(settings)


def test_put_get_exists_delete_round_trip_with_tenant_key():
    storage = make_storage(
        f"test-bucket-{uuid.uuid4().hex[:8]}"
    )  # new bucket: also tests "create if missing"
    tenant_id = str(uuid.uuid4())
    key = build_tenant_key(tenant_id, "calls", "call-1", "transcript.json")

    async def scenario():
        stored = await storage.put_object(key, b'{"hello": "gcs"}', "application/json")
        assert stored.key == f"tenants/{tenant_id}/calls/call-1/transcript.json"
        assert stored.size_bytes == 16
        assert await storage.exists(key) is True
        assert await storage.get_object(key) == b'{"hello": "gcs"}'

        await storage.put_object(key, b"second version", "text/plain")  # overwrite = idempotent retry
        assert await storage.get_object(key) == b"second version"

        await storage.delete_object(key)
        assert await storage.exists(key) is False
        await storage.delete_object(key)  # deleting twice is fine

    asyncio.run(scenario())


def test_missing_object_raises_not_found():
    storage = make_storage("voice-agent-test")
    key = build_tenant_key(str(uuid.uuid4()), "missing", "nothing.bin")

    async def scenario():
        assert await storage.exists(key) is False
        with pytest.raises(StorageObjectNotFoundError):
            await storage.get_object(key)

    asyncio.run(scenario())


def test_tenants_do_not_see_each_others_objects():
    storage = make_storage("voice-agent-test")
    first_key = build_tenant_key(str(uuid.uuid4()), "notes.txt")
    second_key = build_tenant_key(str(uuid.uuid4()), "notes.txt")

    async def scenario():
        await storage.put_object(first_key, b"tenant one", "text/plain")
        assert await storage.exists(second_key) is False
        await storage.delete_object(first_key)

    asyncio.run(scenario())

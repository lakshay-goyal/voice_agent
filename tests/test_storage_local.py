"""Tests for the local Cloud Storage provider, the tenant key builder and the storage factory."""

import asyncio

import pytest

from shared.config import Settings
from shared.storage import (
    InvalidStorageKeyError,
    StorageObjectNotFoundError,
    build_tenant_key,
    create_storage_provider,
    validate_storage_key,
)
from shared.storage.local_provider import LocalStorageProvider

TENANT_ID = "00000000-0000-0000-0000-000000000001"


def test_put_get_exists_delete_round_trip(tmp_path):
    storage = LocalStorageProvider(str(tmp_path))
    key = build_tenant_key(TENANT_ID, "calls", "call-1", "transcript.json")

    stored = asyncio.run(storage.put_object(key, b'{"hello": "world"}', "application/json"))

    assert stored.key == key
    assert stored.size_bytes == 18
    assert stored.content_type == "application/json"
    assert asyncio.run(storage.exists(key)) is True
    assert asyncio.run(storage.get_object(key)) == b'{"hello": "world"}'
    assert (tmp_path / "tenants" / TENANT_ID / "calls" / "call-1" / "transcript.json").is_file()

    asyncio.run(storage.delete_object(key))
    assert asyncio.run(storage.exists(key)) is False


def test_put_overwrites_same_key(tmp_path):
    storage = LocalStorageProvider(str(tmp_path))
    key = build_tenant_key(TENANT_ID, "calls", "call-1", "transcript.json")
    asyncio.run(storage.put_object(key, b"first", "text/plain"))
    asyncio.run(storage.put_object(key, b"second", "text/plain"))
    assert asyncio.run(storage.get_object(key)) == b"second"


def test_get_missing_object_raises_not_found(tmp_path):
    storage = LocalStorageProvider(str(tmp_path))
    with pytest.raises(StorageObjectNotFoundError):
        asyncio.run(storage.get_object(build_tenant_key(TENANT_ID, "missing.txt")))


def test_delete_missing_object_is_fine(tmp_path):
    storage = LocalStorageProvider(str(tmp_path))
    asyncio.run(storage.delete_object(build_tenant_key(TENANT_ID, "missing.txt")))


@pytest.mark.parametrize(
    "bad_key",
    [
        "tenants/t1/../t2/secret.txt",
        "tenants/../../etc/passwd",
        "/etc/passwd",
        "tenants/t1//file.txt",
        "tenants\\t1\\file.txt",
        "other/t1/file.txt",
        "tenants/t1",
    ],
)
def test_path_traversal_and_unscoped_keys_are_rejected(tmp_path, bad_key):
    storage = LocalStorageProvider(str(tmp_path))
    with pytest.raises(InvalidStorageKeyError):
        asyncio.run(storage.put_object(bad_key, b"x", "text/plain"))
    with pytest.raises(InvalidStorageKeyError):
        asyncio.run(storage.get_object(bad_key))


def test_symlink_escaping_root_is_rejected(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "root"
    (root / "tenants").mkdir(parents=True)
    (root / "tenants" / "t1").symlink_to(outside)
    storage = LocalStorageProvider(str(root))
    with pytest.raises(InvalidStorageKeyError):
        asyncio.run(storage.put_object("tenants/t1/file.txt", b"x", "text/plain"))


def test_build_tenant_key_joins_parts():
    assert build_tenant_key("t1", "calls", "c1", "transcript.json") == "tenants/t1/calls/c1/transcript.json"


def test_build_tenant_key_accepts_parts_with_slashes():
    assert build_tenant_key("t1", "knowledge/doc.pdf") == "tenants/t1/knowledge/doc.pdf"


@pytest.mark.parametrize("bad_part", ["..", "../t2", "a/../b", "", "a//b", "."])
def test_build_tenant_key_rejects_traversal(bad_part):
    with pytest.raises(InvalidStorageKeyError):
        build_tenant_key("t1", bad_part, "file.txt")


def test_build_tenant_key_rejects_bad_tenant_id():
    with pytest.raises(InvalidStorageKeyError):
        build_tenant_key("..", "file.txt")


def test_build_tenant_key_needs_a_part():
    with pytest.raises(InvalidStorageKeyError):
        build_tenant_key("t1")


def test_validate_storage_key_returns_good_key():
    assert validate_storage_key("tenants/t1/a.txt") == "tenants/t1/a.txt"


def test_factory_local(tmp_path):
    storage = create_storage_provider(Settings(storage_provider="local", storage_local_root=str(tmp_path)))
    assert isinstance(storage, LocalStorageProvider)


def test_factory_unknown_provider_raises():
    with pytest.raises(ValueError):
        create_storage_provider(Settings(storage_provider="floppy-disk"))

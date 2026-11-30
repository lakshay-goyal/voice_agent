"""Customer, call and file APIs preserve tenant boundaries and error responses; no Docker needed."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from datetime import datetime, timezone
from uuid import UUID

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.api_service.artifacts.routes import get_storage_provider, router as artifacts_router
from services.api_service.calls.routes import router as calls_router
from services.api_service.customers.routes import router as customers_router
from services.api_service.dependencies import TenantContext, get_database, require_tenant
from shared.storage import StorageObjectNotFoundError

ACME_TENANT_ID = UUID("00000000-0000-0000-0000-000000000001")
GLOBEX_TENANT_ID = UUID("00000000-0000-0000-0000-000000000002")
CUSTOMER_ID = UUID("11111111-1111-1111-1111-111111111111")
CALL_ID = UUID("22222222-2222-2222-2222-222222222222")
ARTIFACT_ID = UUID("33333333-3333-3333-3333-333333333333")
MISSING_ID = UUID("99999999-9999-9999-9999-999999999999")
CREATED_AT = datetime(2026, 11, 1, tzinfo=timezone.utc)


class FakeDatabase:
    """Owns Acme rows and records SQL so tests exercise the real repository tenant filters."""

    def __init__(self):
        self.queries: list[tuple[str, tuple]] = []
        self.duplicate_customer = False
        self.customer = {
            "id": CUSTOMER_ID,
            "tenant_id": ACME_TENANT_ID,
            "full_name": "Ada",
            "phone_number": "+15551234567",
            "email": None,
            "notes": None,
            "do_not_call": False,
            "consent_status": "granted",
            "timezone": None,
            "created_at": CREATED_AT,
        }
        self.artifact = {
            "id": ARTIFACT_ID,
            "call_id": CALL_ID,
            "kind": "transcript",
            "storage_key": f"tenants/{ACME_TENANT_ID}/calls/{CALL_ID}/transcript.txt",
            "content_type": "text/plain",
            "size_bytes": 5,
            "created_at": CREATED_AT,
        }

    async def fetchrow(self, query: str, *arguments):
        self.queries.append((query, arguments))
        if arguments[0] != ACME_TENANT_ID:
            return None
        if "INSERT INTO customers" in query:
            if self.duplicate_customer:
                raise asyncpg.UniqueViolationError("duplicate phone")
            return self.customer
        if "UPDATE customers" in query:
            if arguments[1] != CUSTOMER_ID:
                return None
            if arguments[2] is not None:
                self.customer["do_not_call"] = arguments[2]
            if arguments[3] is not None:
                self.customer["consent_status"] = arguments[3]
            return self.customer
        if "FROM customers" in query and "FROM calls" not in query:
            return self.customer if arguments[1] == CUSTOMER_ID else None
        if "FROM call_artifacts" in query:
            return self.artifact if arguments[1] == ARTIFACT_ID else None
        if "FROM calls" in query:
            return {"id": CALL_ID, "tenant_id": ACME_TENANT_ID} if arguments[1] == CALL_ID else None
        raise AssertionError(f"Unexpected query: {query}")

    async def fetch(self, query: str, *arguments):
        self.queries.append((query, arguments))
        if arguments[0] != ACME_TENANT_ID:
            return []
        if "FROM call_artifacts" in query:
            return [self.artifact]
        if "FROM calls" in query:
            return [{"id": CALL_ID, "tenant_id": ACME_TENANT_ID}]
        if "FROM customers" in query:
            return [self.customer]
        return []

    async def fetchval(self, query: str, *arguments):
        self.queries.append((query, arguments))
        return 1 if arguments == (ACME_TENANT_ID, CALL_ID) else None


class FakeStorage:
    """Records file reads and can simulate a stale database reference."""

    def __init__(self, missing: bool = False):
        self.keys: list[str] = []
        self.missing = missing

    async def get_object(self, key: str) -> bytes:
        self.keys.append(key)
        if self.missing:
            raise StorageObjectNotFoundError(key)
        return b"hello"


def make_client(database, storage=None, tenant_id=ACME_TENANT_ID, role="admin") -> TestClient:
    app = FastAPI()
    app.include_router(customers_router)
    app.include_router(calls_router)
    app.include_router(artifacts_router)
    app.dependency_overrides[get_database] = lambda: database
    app.dependency_overrides[require_tenant] = lambda: TenantContext(tenant_id=tenant_id, role=role)
    app.dependency_overrides[get_storage_provider] = lambda: storage
    return TestClient(app)


@pytest.mark.parametrize(
    "path,detail",
    [
        (f"/api/customers/{CUSTOMER_ID}", "Customer not found"),
        (f"/api/customers/{CUSTOMER_ID}/calls", "Customer not found"),
        (f"/api/calls/{CALL_ID}", "Call not found"),
        (f"/api/calls/{CALL_ID}/timeline", "Call not found"),
        (f"/api/calls/{CALL_ID}/artifacts", "Call not found"),
        (f"/api/artifacts/{ARTIFACT_ID}/download", "Artifact not found"),
    ],
)
def test_other_tenant_ids_answer_404_before_any_child_or_storage_reads(path, detail):
    database = FakeDatabase()
    storage = FakeStorage()
    response = make_client(database, storage, tenant_id=GLOBEX_TENANT_ID).get(path)

    assert response.status_code == 404
    assert response.json() == {"detail": detail}
    assert len(database.queries) == 1
    query, arguments = database.queries[0]
    assert "tenant_id = $1" in query
    assert arguments[0] == GLOBEX_TENANT_ID
    assert storage.keys == []


def test_duplicate_customer_keeps_conflict_response():
    database = FakeDatabase()
    database.duplicate_customer = True

    response = make_client(database).post(
        "/api/customers", json={"full_name": "Ada", "phone_number": "+15551234567"}
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "A customer with this phone number already exists"}
    assert database.queries[0][1][0] == ACME_TENANT_ID


def test_customer_creation_uses_authenticated_tenant_and_keeps_created_response():
    database = FakeDatabase()
    response = make_client(database).post(
        "/api/customers",
        json={"full_name": "Ada", "phone_number": "+15551234567", "tenant_id": str(GLOBEX_TENANT_ID)},
    )

    assert response.status_code == 201
    assert response.json()["tenant_id"] == str(ACME_TENANT_ID)
    assert database.queries[0][1][0] == ACME_TENANT_ID


def test_consent_patch_preserves_unspecified_fields_and_rejects_wrong_tenant():
    database = FakeDatabase()
    response = make_client(database).patch(
        f"/api/customers/{CUSTOMER_ID}/consent", json={"do_not_call": True}
    )
    assert response.status_code == 200
    assert response.json()["do_not_call"] is True
    assert response.json()["consent_status"] == "granted"

    response = make_client(database, tenant_id=GLOBEX_TENANT_ID).patch(
        f"/api/customers/{CUSTOMER_ID}/consent", json={"consent_status": "revoked"}
    )
    assert response.status_code == 404
    assert response.json() == {"detail": "Customer not found"}
    assert database.customer["consent_status"] == "granted"


def test_viewer_cannot_change_customer_consent():
    database = FakeDatabase()
    response = make_client(database, role="viewer").patch(
        f"/api/customers/{CUSTOMER_ID}/consent", json={"do_not_call": True}
    )
    assert response.status_code == 403
    assert database.queries == []


@pytest.mark.parametrize(
    "path",
    [f"/api/calls/{CALL_ID}", f"/api/calls/{CALL_ID}/timeline", f"/api/customers/{CUSTOMER_ID}/calls"],
)
def test_owned_call_views_scope_every_child_query_to_authenticated_tenant(path):
    database = FakeDatabase()
    response = make_client(database).get(path)

    assert response.status_code == 200
    assert len(database.queries) >= 2
    for query, arguments in database.queries:
        assert "tenant_id = $1" in query
        assert arguments[0] == ACME_TENANT_ID


def test_missing_call_answers_same_404_as_another_tenant():
    database = FakeDatabase()
    response = make_client(database).get(f"/api/calls/{MISSING_ID}")
    assert response.status_code == 404
    assert response.json() == {"detail": "Call not found"}
    assert len(database.queries) == 1


def test_artifact_reference_outside_tenant_folder_never_reads_storage():
    database = FakeDatabase()
    database.artifact["storage_key"] = f"tenants/{GLOBEX_TENANT_ID}/private.txt"
    storage = FakeStorage()

    response = make_client(database, storage).get(f"/api/artifacts/{ARTIFACT_ID}/download")

    assert response.status_code == 404
    assert response.json() == {"detail": "Artifact not found"}
    assert storage.keys == []


def test_missing_storage_file_keeps_specific_404_response():
    database = FakeDatabase()
    storage = FakeStorage(missing=True)
    response = make_client(database, storage).get(f"/api/artifacts/{ARTIFACT_ID}/download")
    assert response.status_code == 404
    assert response.json() == {"detail": "Artifact file is missing from storage"}
    assert storage.keys == [database.artifact["storage_key"]]


def test_artifact_download_preserves_bytes_type_and_attachment_name():
    database = FakeDatabase()
    storage = FakeStorage()
    response = make_client(database, storage).get(f"/api/artifacts/{ARTIFACT_ID}/download")
    assert response.status_code == 200
    assert response.content == b"hello"
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.headers["content-disposition"] == 'attachment; filename="transcript.txt"'
    assert storage.keys == [database.artifact["storage_key"]]

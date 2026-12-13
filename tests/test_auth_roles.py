"""Unit tests for roles, require_writer and the login attempt limiter (no Docker needed)."""

from uuid import uuid4

import pytest
from fastapi import HTTPException

from services.api_service.auth.roles import can_create_role, can_manage_users, can_write
from services.api_service.auth.service import LoginAttemptLimiter
from services.api_service.dependencies import TenantContext, require_writer


def test_only_owner_and_admin_can_write():
    assert can_write("owner") is True
    assert can_write("admin") is True
    assert can_write("viewer") is False
    assert can_write("") is False


def test_require_writer_rejects_viewers_with_403():
    viewer = TenantContext(tenant_id=uuid4(), role="viewer", user_id=uuid4())
    with pytest.raises(HTTPException) as raised:
        require_writer(viewer)
    assert raised.value.status_code == 403


def test_require_writer_lets_writers_through():
    owner = TenantContext(tenant_id=uuid4(), role="owner", user_id=uuid4())
    assert require_writer(owner) is owner


def test_api_key_callers_default_to_admin_for_backward_compatibility():
    api_key_caller = TenantContext(tenant_id=uuid4())
    assert api_key_caller.role == "admin"
    assert api_key_caller.user_id is None
    assert require_writer(api_key_caller) is api_key_caller


def test_user_management_roles():
    assert can_manage_users("owner") and can_manage_users("admin")
    assert not can_manage_users("viewer")


def test_only_an_owner_may_create_an_owner():
    assert can_create_role("owner", "owner") is True
    assert can_create_role("admin", "owner") is False
    assert can_create_role("admin", "admin") is True
    assert can_create_role("admin", "viewer") is True
    assert can_create_role("viewer", "viewer") is False
    assert can_create_role("owner", "root") is False


def test_limiter_blocks_after_max_failures_and_forgets_after_the_window():
    limiter = LoginAttemptLimiter(max_failures=3, window_seconds=60)
    key = LoginAttemptLimiter.make_key("Acme", " Owner@Acme.example ")
    assert key == "acme|owner@acme.example"
    for second in range(3):
        assert limiter.is_blocked(key, now=100.0 + second) is False
        limiter.record_failure(key, now=100.0 + second)
    assert limiter.is_blocked(key, now=103.0) is True
    assert limiter.is_blocked(key, now=200.0) is False  # all failures are older than the window


def test_limiter_reset_after_success():
    limiter = LoginAttemptLimiter(max_failures=2, window_seconds=60)
    limiter.record_failure("k", now=1.0)
    limiter.record_failure("k", now=2.0)
    assert limiter.is_blocked("k", now=3.0)
    limiter.reset("k")
    assert not limiter.is_blocked("k", now=3.0)

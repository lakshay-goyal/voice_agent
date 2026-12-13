"""Prove architectural checks reject layer leaks and accept normal Python modules; no Docker needed."""

from pathlib import Path

import pytest

from scripts.check_repository_structure import check_python_module, check_repository


@pytest.mark.parametrize(
    ("path", "source", "message"),
    [
        (
            "shared/example.py",
            "from services.api_service import dependencies",
            "Shared code must not import a service.",
        ),
        ("shared/example.py", "import services.billing.repository", "Shared code must not import a service."),
        (
            "services/example/repository.py",
            "from fastapi import HTTPException",
            "Keep HTTP handling outside services and repositories.",
        ),
        (
            "services/example/service.py",
            "import httpx",
            "Keep HTTP handling outside services and repositories.",
        ),
        (
            "services/example/routes.py",
            "from . import repository",
            "Routes call a feature service, not a repository.",
        ),
        (
            "services/example/routes.py",
            "from services.example.repository import find_customer",
            "Routes call a feature service, not a repository.",
        ),
        (
            "services/example/service.py",
            "async def load(connection):\n    return await connection.fetch('SELECT 1')",
            "Move database queries into a repository module.",
        ),
        (
            "services/example/routes.py",
            "async def save(database):\n    async with database.transaction():\n        pass",
            "Feature services own transaction boundaries.",
        ),
    ],
)
def test_layer_leaks_have_actionable_file_and_line(path, source, message):
    violations = check_python_module(Path(path), source)
    assert any(violation.message == message for violation in violations)
    assert all(violation.path == path and violation.line > 0 for violation in violations)


@pytest.mark.parametrize(
    ("path", "source"),
    [
        (
            "services/example/customer_repository.py",
            "async def load(connection):\n    return await connection.fetch('SELECT 1')",
        ),
        (
            "services/example/service.py",
            "from services.example import repository\nasync def load(database):\n    return await repository.load(database)",
        ),
        ("services/example/routes.py", "from services.example import service"),
        (
            "shared/events/outbox.py",
            "async def save(connection):\n    await connection.execute('INSERT INTO outbox_events VALUES (1)')",
        ),
        ("services/example/service.py", '"""SELECT is a word in documentation, not a query."""'),
    ],
)
def test_normal_layer_boundaries_are_allowed(path, source):
    assert check_python_module(Path(path), source) == []


def test_syntax_error_is_reported_with_its_file():
    violations = check_python_module(Path("services/example/service.py"), "def broken(")
    assert len(violations) == 1
    assert "Invalid Python" in str(violations[0])


def test_repository_scan_checks_both_shared_and_service_modules(tmp_path):
    for directory in ("shared", "services/example"):
        (tmp_path / directory).mkdir(parents=True)
    (tmp_path / "shared/example.py").write_text("import services.example")
    (tmp_path / "services/example/service.py").write_text("import fastapi")
    violations = check_repository(tmp_path)
    assert {violation.path for violation in violations} == {
        "shared/example.py",
        "services/example/service.py",
    }

"""
The audit writer is a TERMINAL consumer: writing an audit row must never emit
another event. These tests prove it with a fake connection that records SQL.
"""

import ast
import asyncio
import inspect

import pytest

import services.audit_writer.consumer as audit_consumer_module
import services.audit_writer.repository as audit_repository_module
from services.audit_writer.consumer import AuditWriterConsumer, MissingEventTenantError
from shared.events import DomainEvent, EventType
from shared.tenancy import SECOND_TENANT_ID


class RecordingConnection:
    """Pretends to be an asyncpg connection and remembers every SQL statement."""

    def __init__(self):
        self.statements: list[tuple[str, tuple]] = []

    async def fetchval(self, query: str, *args):
        self.statements.append((query, args))
        return 1

    async def execute(self, query: str, *args):
        self.statements.append((query, args))
        return "INSERT 0 1"

    async def fetchrow(self, query: str, *args):
        self.statements.append((query, args))
        return None

    async def fetch(self, query: str, *args):
        self.statements.append((query, args))
        return []


def build_consumer() -> AuditWriterConsumer:
    return AuditWriterConsumer(database=None, event_bus=None, settings=None)


def test_audit_writer_only_inserts_one_audit_row():
    connection = RecordingConnection()
    event = DomainEvent(
        event_type=EventType.CALL_STARTED,
        tenant_id=SECOND_TENANT_ID,
        source_service="api",
        payload={"customer_phone": "+15551234567", "apiKey": "secret-value"},
    )

    asyncio.run(build_consumer().handle_event(event, connection))

    assert len(connection.statements) == 1
    query, args = connection.statements[0]
    assert "INSERT INTO audit_log" in query
    assert "outbox_events" not in query
    # tenant_id is stored on the row
    assert args[1] == SECOND_TENANT_ID
    # payload is masked
    stored_payload = args[6]
    assert stored_payload["customer_phone"] != "+15551234567"
    assert stored_payload["apiKey"] == "***"


def test_audit_writer_refuses_events_without_tenant():
    connection = RecordingConnection()
    event = DomainEvent(event_type=EventType.CALL_STARTED, tenant_id=None)
    with pytest.raises(MissingEventTenantError):
        asyncio.run(build_consumer().handle_event(event, connection))
    assert connection.statements == []


def names_used_in_module(module) -> set[str]:
    """Every imported name, variable name and attribute name used in a module's code (not docstrings)."""
    tree = ast.parse(inspect.getsource(module))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.name)
    return names


def sql_strings_in_module(module) -> str:
    """All string constants of a module joined together (SQL lives in strings)."""
    tree = ast.parse(inspect.getsource(module))
    texts = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    return "\n".join(texts)


def test_audit_modules_never_use_the_outbox():
    for module in (audit_consumer_module, audit_repository_module):
        assert "save_event_to_outbox" not in names_used_in_module(module), module.__name__
        assert "create_follow_up" not in names_used_in_module(module), module.__name__
    assert "outbox_events" not in sql_strings_in_module(audit_repository_module)


@pytest.mark.parametrize(
    "event_type, payload",
    [
        (
            EventType.CALL_REPORT_RECEIVED,
            {"transcript": "my number is +15551234567", "summary": "order status"},
        ),
        (EventType.CALL_POST_PROCESSED, {"intent": "order_status", "resolution_status": "resolved"}),
        (
            EventType.BILLING_USAGE_ACCRUED,
            {"invoice_id": "i-1", "amount": "0.010000", "invoice_subtotal": "0.26"},
        ),
    ],
)
def test_new_workflow_events_are_audited_with_one_row_and_no_follow_up(event_type, payload):
    connection = RecordingConnection()
    event = DomainEvent(event_type=event_type, tenant_id=SECOND_TENANT_ID, payload=payload)

    asyncio.run(build_consumer().handle_event(event, connection))

    assert len(connection.statements) == 1
    query, args = connection.statements[0]
    assert "INSERT INTO audit_log" in query
    assert "+15551234567" not in str(args)

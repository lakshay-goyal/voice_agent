"""Unit tests for the pure tool authorization decision (no database)."""

from services.api_service.tools.authorization import (
    REASON_ALLOWED,
    REASON_NO_TENANT_PERMISSION,
    REASON_NOT_ENABLED_FOR_AGENT,
    REASON_TENANT_DENIED,
    decide_tool_access,
    read_enabled_tools,
)

AGENT_TOOLS = ["search_knowledge_base", "create_support_ticket"]


def test_allowed_when_tenant_allows_and_agent_enables_the_tool():
    decision = decide_tool_access("create_support_ticket", True, AGENT_TOOLS)
    assert decision.allowed is True
    assert decision.reason == REASON_ALLOWED


def test_missing_tenant_permission_row_means_denied():
    decision = decide_tool_access("create_support_ticket", None, AGENT_TOOLS)
    assert decision.allowed is False
    assert decision.reason == REASON_NO_TENANT_PERMISSION


def test_tenant_can_switch_a_tool_off():
    decision = decide_tool_access("create_support_ticket", False, AGENT_TOOLS)
    assert decision.allowed is False
    assert decision.reason == REASON_TENANT_DENIED


def test_tool_must_be_enabled_in_the_agent_config():
    decision = decide_tool_access("schedule_callback", True, AGENT_TOOLS)
    assert decision.allowed is False
    assert decision.reason == REASON_NOT_ENABLED_FOR_AGENT


def test_tenant_denial_wins_even_if_agent_enables_the_tool():
    assert decide_tool_access("search_knowledge_base", False, AGENT_TOOLS).allowed is False


def test_read_enabled_tools_ignores_bad_json_values():
    assert read_enabled_tools(None) == []
    assert read_enabled_tools({"tool": "x"}) == []
    assert read_enabled_tools(["lookup_order"]) == ["lookup_order"]

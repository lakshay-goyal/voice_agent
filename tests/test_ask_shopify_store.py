"""Verify Shopify Ask uses the trusted tenant mapping and accepts public questions only. No Docker."""

import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from services.api_service.tools import ask_shopify_store
from services.api_service.tools.ask_shopify_store import AskShopifyStoreTool
from services.api_service.tools.base_tool import ToolArgumentError, ToolContext
from shared.config import Settings


def make_context():
    return ToolContext(
        database=AsyncMock(),
        settings=Settings(shopify_ask_profile_url="https://agent.example/profile.json"),
        tenant_id=uuid4(),
        call_id=uuid4(),
        customer_id=uuid4(),
        agent_config_id=None,
        correlation_id=None,
    )


def test_shopify_ask_uses_tenant_shop_and_sends_only_public_question(monkeypatch):
    context = make_context()
    lookup = AsyncMock(return_value="heeman-test.myshopify.com")
    monkeypatch.setattr(ask_shopify_store.repository, "find_shopify_ask_hostname", lookup)

    def respond(request):
        assert str(request.url) == "https://heeman-test.myshopify.com/api/ucp/mcp"
        assert request.read().decode().find(str(context.customer_id)) == -1
        assert b'"name":"ask_business"' in request.content
        assert b'"ask":{"query":"What do you sell?"}' in request.content
        return httpx.Response(200, json={"result": {"structuredContent": {"answer": {"plain": "Furniture"}}}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(ask_shopify_store.httpx, "AsyncClient", lambda: client)

    result = asyncio.run(AskShopifyStoreTool().run(context, {"question": "What do you sell?"}))
    assert result == {"found": True, "answer": "Furniture"}
    lookup.assert_awaited_once_with(context.tenant_id, context.database)


def test_shopify_ask_rejects_contact_details_before_looking_up_store(monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(ask_shopify_store.repository, "find_shopify_ask_hostname", lookup)
    with pytest.raises(ToolArgumentError):
        asyncio.run(
            AskShopifyStoreTool().run(make_context(), {"question": "Email me at private@example.com"})
        )
    lookup.assert_not_awaited()


def test_shopify_ask_does_not_use_untrusted_host(monkeypatch):
    lookup = AsyncMock(return_value="a.myshopify.com.evil.example")
    monkeypatch.setattr(ask_shopify_store.repository, "find_shopify_ask_hostname", lookup)
    outbound = AsyncMock()
    monkeypatch.setattr(ask_shopify_store.httpx, "AsyncClient", outbound)
    result = asyncio.run(AskShopifyStoreTool().run(make_context(), {"question": "What do you sell?"}))
    assert result["found"] is False
    outbound.assert_not_called()

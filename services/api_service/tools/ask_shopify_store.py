"""Read public store information through Shopify's store-scoped Ask MCP."""

import asyncio
import re

import httpx

from services.api_service.tools import repository
from services.api_service.tools.base_tool import Tool, ToolArgumentError, ToolContext, require_argument
from shared.security.redaction import mask_pii_text

SHOP_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.myshopify\.com")
MAX_QUESTION_CHARS = 500
MAX_ANSWER_CHARS = 1200
ASK_TIMEOUT_SECONDS = 5


class AskShopifyStoreTool(Tool):
    """Answer general questions from the Shopify store mapped to this tenant."""

    name = "ask_shopify_store"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        question = require_argument(arguments, "question")
        if not isinstance(question, str) or not question.strip() or len(question) > MAX_QUESTION_CHARS:
            raise ToolArgumentError("Provide a public store question of at most 500 characters")
        if mask_pii_text(question) != question:
            raise ToolArgumentError("Ask a general store question without personal details")

        profile = context.settings.shopify_ask_profile_url
        if not profile:
            return {"found": False, "message": "The live Shopify support tool is unavailable."}
        hostname = await repository.find_shopify_ask_hostname(context.tenant_id, context.database)
        if not hostname or not SHOP_HOST.fullmatch(hostname):
            return {"found": False, "message": "This tenant has no Shopify support store configured."}

        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "ask_business",
                "arguments": {
                    "meta": {"ucp-agent": {"profile": profile}},
                    "ask": {"query": question.strip()},
                },
            },
        }
        try:
            async with asyncio.timeout(ASK_TIMEOUT_SECONDS), httpx.AsyncClient() as client:
                response = await client.post(f"https://{hostname}/api/ucp/mcp", json=payload)
                response.raise_for_status()
                answer = read_answer(response.json())
        except (TimeoutError, httpx.HTTPError, ValueError):
            return {
                "found": False,
                "message": "Shopify did not respond in time or could not answer. Use local sources.",
            }
        if not answer:
            return {"found": False, "message": "Shopify returned no answer. Use local sources."}
        return {"found": True, "answer": answer}


def read_answer(response: object) -> str:
    if not isinstance(response, dict) or response.get("error"):
        return ""
    result = response.get("result")
    if not isinstance(result, dict) or result.get("isError"):
        return ""
    content = result.get("structuredContent")
    answer = content.get("answer") if isinstance(content, dict) else None
    plain = answer.get("plain") if isinstance(answer, dict) else None
    return plain.strip()[:MAX_ANSWER_CHARS] if isinstance(plain, str) else ""

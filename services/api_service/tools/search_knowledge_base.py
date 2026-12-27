"""
Tool: search the tenant's help articles so the agent can answer questions (RAG).

The search itself (vector -> full text -> simple text) lives in
services/api_service/knowledge/search.py, because other tools use it too.
"""

from services.api_service.knowledge.search import KnowledgeSearcher
from services.api_service.tools.base_tool import Tool, ToolContext, require_argument

MAX_RESULTS = 3


class SearchKnowledgeBaseTool(Tool):
    """Find relevant tenant articles (help and policy) for the agent's answer."""

    name = "search_knowledge_base"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        query = str(require_argument(arguments, "query"))
        searcher = KnowledgeSearcher(context.settings)
        method, articles = await searcher.search(context.database, context.tenant_id, query, MAX_RESULTS)
        if not articles:
            return {"found": 0, "articles": [], "message": "No help article matches this question."}
        return {"found": len(articles), "articles": articles, "search_method": method}

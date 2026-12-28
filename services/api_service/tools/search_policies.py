"""
Tool: what do the company's official policies say (refunds, returns, shipping, ...)?

Policies are knowledge articles with category 'policy'. They are searched separately from
the help articles, so the agent never presents a how-to text as an official rule.
"""

from services.api_service.knowledge import repository as knowledge_repository
from services.api_service.knowledge.search import KnowledgeSearcher
from services.api_service.tools.base_tool import Tool, ToolContext

POLICY_CATEGORY = "policy"
MAX_POLICIES = 3  # the agent reads them out loud, so only the best matches
MAX_POLICY_TITLES = 20


class SearchPoliciesTool(Tool):
    """Find the tenant's policies that answer a question, or list their titles."""

    name = "search_policies"

    def __init__(self, searcher: KnowledgeSearcher | None = None):
        self._searcher = searcher  # None = created from the settings; tests pass their own

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        query = str(arguments.get("query") or "").strip()
        if not query:
            return await self._list_titles(context)

        searcher = self._searcher or KnowledgeSearcher(context.settings)
        _, policies = await searcher.search(
            context.database, context.tenant_id, query, MAX_POLICIES, category=POLICY_CATEGORY
        )
        if not policies:
            return {
                "found": False,
                "policies": [],
                "message": "No company policy covers this. Do not guess; offer to follow up.",
            }
        return {"found": True, "policies": policies}

    async def _list_titles(self, context: ToolContext) -> dict:
        rows = await knowledge_repository.list_articles(
            context.database, context.tenant_id, MAX_POLICY_TITLES, category=POLICY_CATEGORY
        )
        if not rows:
            return {"found": False, "policies": [], "message": "This company has not published any policies."}
        return {"found": True, "policies": [{"title": row["title"]} for row in rows]}

"""
Business dashboard ("Business dashboard / Campaigns / tenant admin" in the diagram).

`GET /dashboard` returns ONE static HTML page (plain HTML + vanilla JavaScript,
no build step, no CDN). The page itself has no data: the user either logs in
(tenant slug + email + password -> POST /api/auth/login -> JWT sent as
`Authorization: Bearer`) or pastes a tenant API key (sent as `X-Api-Key`).
The JavaScript keeps the token / key in a variable only (never in localStorage
or a cookie), so the dashboard can never see more than that login allows.
"""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

DASHBOARD_FILE = Path(__file__).parent / "static" / "dashboard.html"

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
async def dashboard() -> HTMLResponse:
    html = DASHBOARD_FILE.read_text(encoding="utf-8")
    # no-store: the page is tiny and we want a fresh copy after every deploy.
    return HTMLResponse(content=html, headers={"Cache-Control": "no-store"})

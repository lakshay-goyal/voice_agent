"""
POST /mcp - the HTTP side of the MCP server (streamable HTTP, stateless, JSON answers).

Not a normal FastAPI route: the MCP SDK reads the request and writes the response itself, so
the endpoint is a small ASGI class. It checks the bearer token first; the SDK never sees a
request without a valid one. Only POST exists, because a stateless server has no event
stream (GET) and no session to delete (DELETE); those get 405.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, status
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from services.api_service.mcp_server.protocol import create_mcp_server
from services.api_service.mcp_server.sdk_logging import quiet_mcp_sdk_logs
from services.api_service.mcp_server.service import McpAccessDeniedError, find_call_for_token

MCP_PATH = "/mcp"


def read_bearer_token(authorization_header: str) -> str:
    """The token of "Bearer <token>", or an empty string (which is never accepted)."""
    scheme, _, token = authorization_header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


class McpEndpoint:
    """Authenticate, remember the call on the request, then let the SDK answer."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope, receive)
        app_state = request.app.state
        token = read_bearer_token(request.headers.get("authorization", ""))
        try:
            request.state.mcp_call = await find_call_for_token(app_state.database, app_state.settings, token)
        except McpAccessDeniedError:
            # One answer for every reason, so nobody can find out which call ids exist.
            response = JSONResponse(
                {"detail": "Missing, invalid or expired MCP token"},
                status_code=status.HTTP_401_UNAUTHORIZED,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        await app_state.mcp_session_manager.handle_request(scope, receive, send)


def add_mcp_endpoint(app: FastAPI) -> None:
    app.add_route(MCP_PATH, McpEndpoint(), methods=["POST"], include_in_schema=False)


@asynccontextmanager
async def run_mcp_server(app: FastAPI):
    """
    Keep the SDK's background tasks alive while the app runs. A session manager can only be
    started once, so every app start-up (tests start the same app often) gets a new one.
    """
    quiet_mcp_sdk_logs()
    session_manager = StreamableHTTPSessionManager(create_mcp_server(), json_response=True, stateless=True)
    async with session_manager.run():
        app.state.mcp_session_manager = session_manager
        yield

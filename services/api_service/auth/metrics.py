"""Prometheus metrics for user accounts (shown on the API's /metrics page)."""

from prometheus_client import Counter

AUTH_LOGINS_TOTAL = Counter(
    "api_auth_logins_total",
    "Dashboard login attempts by outcome",
    ["outcome"],  # success | invalid_credentials | rate_limited | misconfigured
)

AUTH_TOKEN_REJECTIONS_TOTAL = Counter(
    "api_auth_token_rejections_total",
    "Bearer tokens rejected by require_tenant",
    ["reason"],  # invalid | inactive_user_or_tenant | misconfigured
)

AUTH_USERS_CREATED_TOTAL = Counter(
    "api_auth_users_created_total",
    "User accounts created through POST /api/users",
    ["role"],
)

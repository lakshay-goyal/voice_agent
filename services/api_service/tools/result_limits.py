"""How many results a tool may return: one rule for every tool with a `limit` argument."""

DEFAULT_RESULT_LIMIT = 5
MAX_RESULT_LIMIT = 10


def read_result_limit(arguments: dict) -> int:
    """The LLM might send a string or a crazy number - keep it between 1 and MAX_RESULT_LIMIT."""
    try:
        limit = int(arguments.get("limit", DEFAULT_RESULT_LIMIT))
    except (TypeError, ValueError, OverflowError):
        limit = DEFAULT_RESULT_LIMIT
    return max(1, min(limit, MAX_RESULT_LIMIT))

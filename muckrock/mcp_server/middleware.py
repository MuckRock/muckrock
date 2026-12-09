"""Middleware for the MCP server"""

# Standard Library
import logging
import time

# Third Party
from mcp.server.auth.middleware.auth_context import get_access_token

logger = logging.getLogger(__name__)


def _is_error(result):
    # Results reach middleware as wire-format dicts or as models
    if isinstance(result, dict):
        return bool(result.get("isError"))
    return bool(getattr(result, "is_error", False))


async def log_tool_calls(ctx, call_next):
    """Log each tool call's name, user, duration and outcome.

    The outcome is "ok", "error" for an error result (a ToolError or an
    unexpected exception, which the SDK logs with its traceback), or
    "exception" for a protocol error raised to the client.
    """
    if ctx.method != "tools/call":
        return await call_next(ctx)
    tool = (ctx.params or {}).get("name")
    token = get_access_token()
    user = token.subject if token else None
    start = time.monotonic()
    outcome = "exception"
    try:
        result = await call_next(ctx)
        outcome = "error" if _is_error(result) else "ok"
        return result
    finally:
        elapsed = round((time.monotonic() - start) * 1000)
        logger.info(
            "mcp tool %s user=%s %dms %s",
            tool,
            user,
            elapsed,
            outcome,
            extra={"tool": tool, "user": user, "elapsed": elapsed, "outcome": outcome},
        )

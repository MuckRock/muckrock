"""Helpers for MCP tools"""

# Django
from django.db import close_old_connections

# Standard Library
import functools

# Third Party
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver.exceptions import ToolError
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import AuthenticationFailed, InvalidToken


def db_tool(func):
    """Wrap a sync tool that uses the ORM.

    Tools run in worker threads outside Django's request cycle, so nothing else
    closes their broken or expired database connections.
    """

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        close_old_connections()
        try:
            return func(*args, **kwargs)
        finally:
            close_old_connections()

    return wrapper


def current_user():
    """The active user the request's bearer token belongs to.

    Raises ToolError if the user no longer exists or is inactive.
    """
    try:
        return JWTAuthentication().get_user(get_access_token().claims)
    except (AuthenticationFailed, InvalidToken) as exc:
        raise ToolError("This token's MuckRock account is unavailable") from exc

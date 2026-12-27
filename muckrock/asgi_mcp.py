"""
ASGI entrypoint for the MCP app (Procfile.mcp).

The main site stays on WSGI; only this process runs under uvicorn.
"""

# Django
import django

# Third Party
import anyio.to_thread
import sentry_sdk

django.setup()

# pylint: disable=wrong-import-position
# Django
from django.conf import settings

# Third Party
from mcp.server.transport_security import TransportSecuritySettings

# MuckRock
from muckrock.mcp_server.server import mcp

# The global scope, so events raised in tool worker threads carry the tag too
sentry_sdk.get_global_scope().set_tag("service", "mcp")


def build_application():
    """The MCP app, with the tool thread pool capped at startup.

    Its lifespan can run only once, so each server process (or test) needs
    its own.
    """
    mcp_app = mcp.streamable_http_app(
        # No sessions to share between uvicorn workers or dynos
        stateless_http=True,
        # SSE keepalive pings hold slow tool calls inside Heroku's router timeouts
        json_response=False,
        # Without allowed hosts, mcp's DNS rebinding protection accepts only localhost
        transport_security=TransportSecuritySettings(
            allowed_hosts=settings.MCP_ALLOWED_HOSTS,
            allowed_origins=settings.MCP_ALLOWED_ORIGINS,
        ),
    )

    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            # Each tool thread holds its own Postgres connection
            limiter = anyio.to_thread.current_default_thread_limiter()
            limiter.total_tokens = settings.MCP_THREAD_LIMIT
        await mcp_app(scope, receive, send)

    return app


application = build_application()

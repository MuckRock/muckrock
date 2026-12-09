"""The MCP server: its auth settings, routes and tools"""

# Django
from django.conf import settings
from django.db import DatabaseError, connection

# Third Party
import anyio.to_thread
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from starlette.responses import JSONResponse

# MuckRock
from muckrock.mcp_server.auth import MuckRockJWTVerifier
from muckrock.mcp_server.middleware import log_tool_calls
from muckrock.mcp_server.utils import current_user, db_tool

mcp = MCPServer(
    "MuckRock",
    instructions=(
        "Tools for MuckRock, a site for filing, tracking and sharing public "
        "records requests."
    ),
    token_verifier=MuckRockJWTVerifier(),
    middleware=[log_tool_calls],
    auth=AuthSettings(
        issuer_url=settings.SQUARELET_URL,
        resource_server_url=settings.MCP_RESOURCE_URL,
        # Squarelet's tokens carry the audience "muckrock", not this server's
        # URL; the verifier checks that audience instead.
        validate_token_resource=False,
    ),
)


@db_tool
def _check_database():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")


@mcp.custom_route("/health", methods=["GET"])
async def health(request):
    """Unauthenticated liveness check that includes the database"""
    try:
        await anyio.to_thread.run_sync(_check_database)
    except DatabaseError:
        return JSONResponse({"status": "error"}, status_code=503)
    return JSONResponse({"status": "ok"})


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
@db_tool
def whoami() -> dict:
    """Return the MuckRock account this connection is signed in as."""
    user = current_user()
    return {"username": user.username, "name": user.profile.full_name}

"""Tests for the MCP app: auth, health check, host checks and thread cap"""

# Django
from django.conf import settings
from django.db import DatabaseError, connections
from django.test import SimpleTestCase, TransactionTestCase

# Standard Library
import asyncio
import json
import time
from contextlib import asynccontextmanager
from unittest import mock
from uuid import uuid4

# Third Party
import anyio.to_thread
import httpx2
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from rest_framework_simplejwt.backends import TokenBackend
from rest_framework_simplejwt.tokens import Token

# MuckRock
from muckrock.asgi_mcp import build_application
from muckrock.core.factories import UserFactory
from muckrock.mcp_server.utils import db_tool

BASE_URL = "http://localhost:8001"


def _key_pair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public = (
        key.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    return private, public


PRIVATE_KEY, PUBLIC_KEY = _key_pair()
OTHER_PRIVATE_KEY, OTHER_PUBLIC_KEY = _key_pair()
# Squarelet's side: signs tokens the way it does for api_v2
SQUARELET = TokenBackend("RS256", PRIVATE_KEY, PUBLIC_KEY, ["muckrock"])


def make_token(uuid, backend=SQUARELET, **claims):
    payload = {
        "token_type": "access",
        "exp": int(time.time()) + 300,
        "jti": uuid4().hex,
        "user_id": str(uuid),
        **claims,
    }
    return backend.encode(payload)


@asynccontextmanager
async def running(app):
    """Run the app's ASGI lifespan around a block, as uvicorn does"""
    to_app, from_app = asyncio.Queue(), asyncio.Queue()
    scope = {"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}
    task = asyncio.create_task(app(scope, to_app.get, from_app.put))
    await to_app.put({"type": "lifespan.startup"})
    message = await from_app.get()
    assert message["type"] == "lifespan.startup.complete", message
    try:
        yield
    finally:
        await to_app.put({"type": "lifespan.shutdown"})
        await from_app.get()
        await task


@asynccontextmanager
async def serving(token=None, **kwargs):
    """A fresh app with its lifespan running, and an HTTP client for it"""
    app = build_application()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    kwargs.setdefault("base_url", BASE_URL)
    async with running(app), httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), headers=headers, **kwargs
    ) as http:
        yield http


async def call_whoami(token):
    """List the tools and call whoami over HTTP, as a remote client would"""
    async with serving(token) as http:
        transport = streamable_http_client(f"{BASE_URL}/mcp", http_client=http)
        # astroid on Python 3.15 reads Client's KW_ONLY marker as a parameter
        # pylint: disable-next=no-value-for-parameter
        async with Client(transport) as client:
            tools = await client.list_tools()
            result = await client.call_tool("whoami", {})
    return [tool.name for tool in tools.tools], result


async def post_mcp(token=None, **kwargs):
    async with serving(token, **kwargs) as http:
        return await http.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )


async def get(path):
    async with serving() as http:
        return await http.get(path)


class ThreadedDBTestCase(TransactionTestCase):
    """For tests whose ORM calls run in tool worker threads.

    Those threads use their own connections, which cannot see rows inside a
    TestCase's open transaction. The flush after each test also removes rows
    data migrations seed, so they are restored for the tests that follow.
    """

    serialized_rollback = True

    def _fixture_teardown(self):
        super()._fixture_teardown()
        for alias in self._databases_names(include_mirrors=False):
            conn = connections[alias]
            # The same rows Django restores at the start of the next test
            # pylint: disable-next=protected-access
            contents = conn._test_serialized_contents
            conn.creation.deserialize_db_from_string(contents)


@mock.patch.object(
    Token,
    "_token_backend",
    TokenBackend("RS256", verifying_key=PUBLIC_KEY, audience=["muckrock"]),
)
class MCPAuthTests(ThreadedDBTestCase):
    """Who can reach the MCP endpoint"""

    def setUp(self):
        self.user = UserFactory(profile__full_name="Ada Lovelace")

    def test_a_muckrock_token_can_list_and_call_tools(self):
        names, result = asyncio.run(call_whoami(make_token(self.user.profile.uuid)))
        assert "whoami" in names
        assert not result.is_error, result
        assert json.loads(result.content[0].text) == {
            "username": self.user.username,
            "name": "Ada Lovelace",
        }

    def test_tool_calls_are_logged_with_the_tokens_user(self):
        with self.assertLogs("muckrock.mcp_server.middleware", "INFO") as logs:
            asyncio.run(call_whoami(make_token(self.user.profile.uuid)))
        [record] = logs.records
        assert record.tool == "whoami"
        assert record.user == str(self.user.profile.uuid)
        assert record.outcome == "ok"

    def test_a_request_without_a_token_is_refused_with_the_metadata_url(self):
        response = asyncio.run(post_mcp())
        assert response.status_code == 401
        assert "/.well-known/oauth-protected-resource/mcp" in (
            response.headers["www-authenticate"]
        )

    def test_a_token_signed_by_another_key_is_refused(self):
        forged = TokenBackend(
            "RS256", OTHER_PRIVATE_KEY, OTHER_PUBLIC_KEY, ["muckrock"]
        )
        token = make_token(self.user.profile.uuid, backend=forged)
        assert asyncio.run(post_mcp(token)).status_code == 401

    def test_an_expired_token_is_refused(self):
        token = make_token(self.user.profile.uuid, exp=int(time.time()) - 60)
        assert asyncio.run(post_mcp(token)).status_code == 401

    def test_a_token_for_another_audience_is_refused(self):
        other = TokenBackend("RS256", PRIVATE_KEY, PUBLIC_KEY, ["documentcloud"])
        token = make_token(self.user.profile.uuid, backend=other)
        assert asyncio.run(post_mcp(token)).status_code == 401

    def test_a_refresh_token_is_refused(self):
        token = make_token(self.user.profile.uuid, token_type="refresh")
        assert asyncio.run(post_mcp(token)).status_code == 401

    def test_an_inactive_user_gets_a_tool_error(self):
        self.user.is_active = False
        self.user.save()
        _names, result = asyncio.run(call_whoami(make_token(self.user.profile.uuid)))
        assert result.is_error
        assert "account is unavailable" in result.content[0].text

    def test_a_request_for_a_configured_host_is_served(self):
        token = make_token(self.user.profile.uuid)
        with self.settings(MCP_ALLOWED_HOSTS=["mcp.example.org"]):
            response = asyncio.run(post_mcp(token, base_url="https://mcp.example.org"))
        assert response.status_code == 200

    def test_a_request_for_another_host_is_refused(self):
        token = make_token(self.user.profile.uuid)
        response = asyncio.run(post_mcp(token, base_url="http://evil.example"))
        assert response.status_code == 421


class MCPAppTests(ThreadedDBTestCase):
    """The unauthenticated routes and process settings"""

    def test_the_metadata_names_squarelet_as_the_authorization_server(self):
        response = asyncio.run(get("/.well-known/oauth-protected-resource/mcp"))
        assert response.status_code == 200
        assert response.json()["authorization_servers"] == [settings.SQUARELET_URL]

    def test_health_reports_ok_without_a_token(self):
        response = asyncio.run(get("/health"))
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    def test_health_reports_a_database_failure(self):
        with mock.patch(
            "muckrock.mcp_server.server._check_database",
            side_effect=DatabaseError("down"),
        ):
            response = asyncio.run(get("/health"))
        assert response.status_code == 503

    def test_startup_caps_the_tool_thread_pool(self):
        async def limit():
            async with running(build_application()):
                return anyio.to_thread.current_default_thread_limiter().total_tokens

        with self.settings(MCP_THREAD_LIMIT=3):
            assert asyncio.run(limit()) == 3


class DBToolTests(SimpleTestCase):
    """Connection housekeeping for tools that use the ORM"""

    @mock.patch("muckrock.mcp_server.utils.close_old_connections")
    def test_stale_connections_are_closed_around_a_failing_tool(self, close):
        @db_tool
        def failing_tool():
            assert close.call_count == 1
            raise ValueError("boom")

        with self.assertRaises(ValueError):
            failing_tool()
        assert close.call_count == 2

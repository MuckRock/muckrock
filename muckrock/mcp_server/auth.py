"""Bearer token verification for the MCP server"""

# Third Party
from mcp.server.auth.provider import AccessToken
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken
from rest_framework_simplejwt.settings import api_settings


class MuckRockJWTVerifier:
    """Accept the Squarelet-issued JWTs that api_v2 accepts"""

    async def verify_token(self, token: str) -> AccessToken | None:
        """Return the token's claims, or None if api_v2 would reject it.

        Checks only the signature, audience, expiry and token type, so it does
        not touch the database; it runs on the event loop.
        """
        try:
            validated = JWTAuthentication().get_validated_token(token.encode())
        except InvalidToken:
            return None
        return AccessToken(
            token=token,
            client_id="squarelet",
            scopes=[],
            expires_at=validated.get("exp"),
            subject=str(validated[api_settings.USER_ID_CLAIM]),
            claims=dict(validated.payload),
        )

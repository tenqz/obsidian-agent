"""Verify access tokens issued by the vault owner's external OAuth provider."""

import asyncio
import os
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
import jwt
from mcp.server.auth.provider import AccessToken

READ_SCOPE = "vault.read"
WRITE_SCOPE = "vault.write"


@dataclass(frozen=True)
class OAuthConfig:
    resource_url: str
    issuer_url: str
    jwks_url: str
    owner_subject: str

    def __post_init__(self) -> None:
        for value in (self.resource_url, self.issuer_url, self.jwks_url):
            url = urlsplit(value)
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username is not None
                or url.password is not None
                or url.query
                or url.fragment
            ):
                raise ValueError(
                    "Configure absolute HTTPS OAuth URLs without credentials, query or fragment."
                )
        if urlsplit(self.resource_url).path != "/mcp":
            raise ValueError("MCP_RESOURCE_URL must use the /mcp endpoint.")
        if not self.owner_subject.strip():
            raise ValueError("MCP_VAULT_OWNER_SUB must identify the owner of the mounted vault.")

    @classmethod
    def from_env(cls) -> "OAuthConfig":
        names = (
            "MCP_RESOURCE_URL",
            "MCP_OAUTH_ISSUER",
            "MCP_OAUTH_JWKS_URL",
            "MCP_VAULT_OWNER_SUB",
        )
        for name in names:
            if not os.getenv(name, "").strip():
                raise ValueError(f"{name} is required for remote HTTP access")
        return cls(*(os.environ[name] for name in names))

    @property
    def metadata_url(self) -> str:
        return (
            f"https://{urlsplit(self.resource_url).netloc}/.well-known/oauth-protected-resource/mcp"
        )


class VaultTokenVerifier:
    """Validate RFC 9068 JWT access tokens against one fixed key set and vault owner."""

    def __init__(self, config: OAuthConfig, jwks_transport: httpx.AsyncBaseTransport | None = None):
        self.config = config
        self._transport = jwks_transport
        self._keys: dict[str, jwt.PyJWK] = {}
        self._expires = 0.0
        self._next_refresh = 0.0
        self._lock = asyncio.Lock()

    async def _signing_key(self, kid: str) -> jwt.PyJWK | None:
        async with self._lock:
            now = time.monotonic()
            if now < self._expires and kid in self._keys:
                return self._keys[kid]
            if now < self._next_refresh:
                return None
            self._next_refresh = now + 30
            async with httpx.AsyncClient(
                transport=self._transport, timeout=5, follow_redirects=False
            ) as client:
                response = await client.get(self.config.jwks_url)
                response.raise_for_status()
            keys = jwt.PyJWKSet.from_dict(response.json()).keys
            self._keys = {
                key.key_id: key
                for key in keys
                if key.key_id
                and key.algorithm_name == "RS256"
                and key.public_key_use in ("sig", None)
            }
            self._expires = now + 300
            return self._keys.get(kid)

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if (
                header.get("alg") != "RS256"
                or str(header.get("typ", "")).lower() not in ("at+jwt", "application/at+jwt")
                or not isinstance(kid, str)
                or not kid
            ):
                return None
            key = await self._signing_key(kid)
            if key is None:
                return None
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                issuer=self.config.issuer_url,
                audience=self.config.resource_url,
                options={"require": ["iss", "aud", "exp", "iat", "jti", "sub", "client_id"]},
            )
            if claims["sub"] != self.config.owner_subject:
                return None
            scope = claims.get("scope", "")
            client_id = claims["client_id"]
            if not isinstance(scope, str) or not isinstance(client_id, str) or not client_id:
                return None
            return AccessToken(
                token=token,
                client_id=client_id,
                scopes=scope.split(),
                expires_at=int(claims["exp"]),
                resource=self.config.resource_url,
                subject=claims["sub"],
                claims={"iss": claims["iss"]},
            )
        except (jwt.PyJWTError, httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError):
            return None

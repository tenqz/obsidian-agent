"""Exercise MCP discovery and tool permissions with a synthetic owner and vault."""

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.mcp.oauth import OAuthConfig, VaultTokenVerifier
from app.mcp.server import create_http_app

RESOURCE = "https://vault.example.test/mcp"
ISSUER = "https://id.example.test/"
CONFIG = OAuthConfig(RESOURCE, ISSUER, ISSUER + "keys", "example-owner")
HEADERS = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25"}


@pytest.fixture(scope="module")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def access_token(signing_key: rsa.RSAPrivateKey, scope: str = "vault.read", **changes: Any) -> str:
    claims = {
        "iss": ISSUER,
        "aud": RESOURCE,
        "sub": "example-owner",
        "client_id": "example-chat-client",
        "iat": int(time.time()),
        "jti": "example-request",
        "exp": int(time.time()) + 600,
        "scope": scope,
        **changes,
    }
    return jwt.encode(
        claims, signing_key, algorithm="RS256", headers={"kid": "example", "typ": "at+jwt"}
    )


@pytest.fixture
def application(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, signing_key: rsa.RSAPrivateKey
) -> Starlette:
    monkeypatch.setenv("VAULT_PATH", str(tmp_path))
    (tmp_path / "example.md").write_text("Example note.", encoding="utf-8")
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key(), as_dict=True)

    def serve_keys(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == CONFIG.jwks_url
        return httpx.Response(
            200, json={"keys": [{**jwk, "kid": "example", "use": "sig", "alg": "RS256"}]}
        )

    verifier = VaultTokenVerifier(CONFIG, jwks_transport=httpx.MockTransport(serve_keys))
    return create_http_app(CONFIG, verifier)


@pytest.fixture
def client(application: Starlette) -> Iterator[TestClient]:
    with TestClient(application, base_url="https://vault.example.test") as session:
        yield session


def request(client: TestClient, token: str, method: str, params: dict[str, Any]) -> httpx.Response:
    return client.post(
        "/mcp",
        headers={**HEADERS, "Authorization": "Bearer " + token},
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )


def call_tool(
    client: TestClient, token: str, name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    response = request(client, token, "tools/call", {"name": name, "arguments": arguments})
    assert response.status_code == 200
    return dict(response.json()["result"])


def test_discovery_and_challenge(client: TestClient) -> None:
    for method in ("GET", "POST", "DELETE"):
        response = client.request(method, "/mcp")
        assert response.status_code == 401
        assert f'resource_metadata="{CONFIG.metadata_url}"' in response.headers["WWW-Authenticate"]
    metadata = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert metadata["resource"] == RESOURCE
    assert metadata["authorization_servers"] == [ISSUER]
    assert metadata["scopes_supported"] == ["vault.read", "vault.write"]


def test_legacy_token_endpoint_is_retired(client: TestClient) -> None:
    assert client.post("/oauth/token").status_code == 404


def test_owner_can_find_tags(
    client: TestClient, signing_key: rsa.RSAPrivateKey, tmp_path: Path
) -> None:
    (tmp_path / "tagged.md").write_text("#example/topic", encoding="utf-8")
    result = call_tool(client, access_token(signing_key), "vault_find_by_tag", {"tag": "example"})
    assert result["structuredContent"]["files"] == ["tagged.md"]


def test_owner_can_find_backlinks(
    client: TestClient, signing_key: rsa.RSAPrivateKey, tmp_path: Path
) -> None:
    (tmp_path / "source.md").write_text("[[example]]", encoding="utf-8")
    result = call_tool(client, access_token(signing_key), "vault_backlinks", {"path": "example.md"})
    assert [match["path"] for match in result["structuredContent"]["matches"]] == ["source.md"]


def test_owner_can_initialize_list_and_read(
    client: TestClient, signing_key: rsa.RSAPrivateKey
) -> None:
    token = access_token(signing_key)
    init = request(
        client,
        token,
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "example", "version": "1"},
        },
    )
    assert init.json()["result"]["serverInfo"]["name"] == "ObsidianVaultAgent"
    tools = request(client, token, "tools/list", {}).json()["result"]["tools"]
    descriptors = {tool["name"]: tool for tool in tools}
    for name, tool in descriptors.items():
        scope = "vault.write" if name == "vault_write" else "vault.read"
        assert tool["_meta"]["securitySchemes"] == [{"type": "oauth2", "scopes": [scope]}]
    result = call_tool(client, token, "vault_read", {"path": "example.md"})
    assert result["structuredContent"]["content"] == "Example note."


def test_write_requires_grant(
    client: TestClient, signing_key: rsa.RSAPrivateKey, tmp_path: Path
) -> None:
    arguments = {"path": "new-note.md", "content": "Synthetic example."}
    denied = call_tool(client, access_token(signing_key), "vault_write", arguments)
    assert denied["isError"]
    assert 'scope="vault.write"' in denied["_meta"]["mcp/www_authenticate"][0]
    assert not (tmp_path / "new-note.md").exists()
    result = call_tool(client, access_token(signing_key, "vault.write"), "vault_write", arguments)
    assert result["structuredContent"]["ok"]
    assert (tmp_path / "new-note.md").read_text(encoding="utf-8") == "Synthetic example."
    denied_read = call_tool(
        client, access_token(signing_key, "vault.write"), "vault_read", {"path": "example.md"}
    )
    assert denied_read["isError"]
    assert 'scope="vault.read"' in denied_read["_meta"]["mcp/www_authenticate"][0]


@pytest.mark.parametrize(
    "changes",
    [
        {"sub": "other-owner"},
        {"aud": "https://other.example.test/mcp"},
        {"iss": "https://other.example.test/"},
        {"exp": 1},
    ],
)
def test_unusable_access_tokens(
    client: TestClient, signing_key: rsa.RSAPrivateKey, changes: dict[str, Any]
) -> None:
    assert (
        request(client, access_token(signing_key, **changes), "tools/list", {}).status_code == 401
    )


def test_remote_configuration_requires_a_private_vault_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MCP_RESOURCE_URL", RESOURCE)
    monkeypatch.setenv("MCP_OAUTH_ISSUER", ISSUER)
    monkeypatch.setenv("MCP_OAUTH_JWKS_URL", CONFIG.jwks_url)
    monkeypatch.delenv("MCP_VAULT_OWNER_SUB", raising=False)
    with pytest.raises(ValueError, match="MCP_VAULT_OWNER_SUB"):
        OAuthConfig.from_env()


@pytest.mark.asyncio
async def test_official_mcp_client_receives_scope_challenge(
    application: Starlette, signing_key: rsa.RSAPrivateKey
) -> None:
    token = access_token(signing_key)
    http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application),
        headers={"Authorization": "Bearer " + token},
    )
    async with application.router.lifespan_context(application), http:
        async with streamable_http_client(RESOURCE, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert "vault_write" in {tool.name for tool in tools.tools}
                result = await session.call_tool(
                    "vault_write", {"path": "example.md", "content": "Example."}
                )
                assert result.isError and result.meta
                assert 'scope="vault.write"' in result.meta["mcp/www_authenticate"][0]

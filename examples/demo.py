"""Use the real MCP client and protected ASGI app with a disposable vault and issuer key."""

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.mcp.oauth import OAuthConfig, VaultTokenVerifier
from app.mcp.server import create_http_app

RESOURCE = "https://vault.example.test/mcp"
ISSUER = "https://identity.example.test"
JWKS = f"{ISSUER}/keys"
OWNER = "demo-observer"


async def demonstrate(directory: Path) -> None:
    os.environ["VAULT_PATH"] = str(directory)
    (directory / "Atlas").mkdir()
    (directory / "Observations").mkdir()
    (directory / "Atlas/Europa.md").write_text(
        "---\ntags: [astronomy/moons]\n---\n# Europa\nAn icy moon of Jupiter.\n",
        encoding="utf-8",
    )
    (directory / "Observations/Night sky.md").write_text(
        "# Sky log\nSpotted [[Atlas/Europa|Europa]] beside Jupiter.\n", encoding="utf-8"
    )

    # The demo controls this one disposable issuer key. No account or network is used.
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    public.update(kid="demo-key", alg="RS256", use="sig")

    def serve_key(request: httpx.Request) -> httpx.Response:
        if str(request.url) == JWKS:
            return httpx.Response(200, json={"keys": [public]})
        return httpx.Response(404)

    config = OAuthConfig(resource_url=RESOURCE, issuer_url=ISSUER, jwks_url=JWKS, owner_subject=OWNER)
    verifier = VaultTokenVerifier(config, jwks_transport=httpx.MockTransport(serve_key))
    app = create_http_app(config, verifier=verifier)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client,
    ):
        challenge = await client.post(RESOURCE)
        if challenge.status_code != 401:
            raise RuntimeError(f"Expected an OAuth challenge, got {challenge.status_code}")
        location = re.search(r'resource_metadata="([^"]+)"', challenge.headers["WWW-Authenticate"])
        if not location:
            raise RuntimeError("The OAuth challenge did not advertise protected resource metadata")
        metadata = await client.get(location[1])
        metadata.raise_for_status()
        if metadata.json()["resource"] != RESOURCE:
            raise RuntimeError("Unexpected resource identifier")
        print("POST /mcp without a token  -> 401")
        print("Discovery                 ->", metadata.json()["resource"])
        now = int(time.time())
        token = jwt.encode(
            {"iss": ISSUER, "sub": OWNER, "aud": RESOURCE, "iat": now, "exp": now + 90,
             "jti": str(uuid4()), "client_id": "demo-client", "scope": "vault.read"},
            key, algorithm="RS256", headers={"kid": "demo-key", "typ": "at+jwt"},
        )
        client.headers["Authorization"] = f"Bearer {token}"
        async with (
            streamable_http_client(RESOURCE, http_client=client) as (reader, writer, _),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            print("MCP session               -> authenticated (demo issuer)")
            for name, argument, field, caption in (
                ("vault_find_by_tag", {"tag": "astronomy"}, "files", "Tag #astronomy"),
                ("vault_backlinks", {"path": "Atlas/Europa.md"}, "matches", "Backlinks to Europa"),
            ):
                response = await session.call_tool(name, argument)
                if response.isError:
                    raise RuntimeError(f"{name} returned a tool error")
                payload = response.structuredContent
                if payload is None:
                    payload = json.loads(response.content[0].text)
                paths = payload[field]
                if not paths:
                    raise RuntimeError(f"No demo results for {name}")
                for item in paths:
                    path = item if isinstance(item, str) else f"{item['path']}:{item['line']}"
                    print(f"{caption:<26}-> {path}")


if __name__ == "__main__":
    logging.getLogger().setLevel(logging.WARNING)
    with TemporaryDirectory(prefix="obsidian-mcp-demo-") as directory:
        asyncio.run(demonstrate(Path(directory)))

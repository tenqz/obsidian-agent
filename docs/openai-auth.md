# Connect a private vault to ChatGPT

The remote MCP endpoint serves one mounted vault. Your identity provider signs the access tokens and handles login and consent. The MCP server grants tool access only to the configured owner.

## Set up the provider

1. Register the complete public MCP URL, including `/mcp`, as an API resource with scopes `vault.read` and `vault.write`. Enable the authorization-code grant and require S256 PKCE. The provider must publish OAuth or OpenID Connect discovery metadata and accept the RFC 8707 `resource` parameter in the authorization and token requests.
2. Create a dedicated, predefined OAuth client for ChatGPT. Register the **exact callback URI shown for your connection**. Enter the client ID and any required client secret in ChatGPT's connection settings. Your provider's discovery document must advertise its accepted token endpoint authentication method.
3. Configure the provider to issue signed JWT access tokens for this API. This verifier accepts RS256 and the access-token header type `at+jwt` (or `application/at+jwt`). It expects a published signing key identified by `kid`, an exact issuer `iss`, the MCP URL in `aud`, an expiry `exp`, issue time `iat`, token ID `jti`, a stable owner `sub`, a `client_id`, and space-separated tool permissions in `scope`. Read tools need `vault.read`. Creating or overwriting a note needs `vault.write`. Grant only the permissions the connection needs.

See [OpenAI's OAuth setup and callback instructions](https://developers.openai.com/plugins/build/auth), the [MCP authorization specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization) and the [JWT access token profile](https://www.rfc-editor.org/rfc/rfc9068).

## Configure the server

Copy `.env.example` to `.env`. Set `OBSIDIAN_VAULT_PATH` to the vault you intend to share, `MCP_RESOURCE_URL` to the public HTTPS URL ending in `/mcp`, `MCP_OAUTH_ISSUER` to your provider's exact issuer and `MCP_OAUTH_JWKS_URL` to its HTTPS signing-key endpoint. Set `MCP_VAULT_OWNER_SUB` to the owner's stable subject registered at that issuer.

```bash
docker compose up -d --build
```

Proxy the public HTTPS origin to the local listener, which Compose binds to `127.0.0.1:8001` by default. Preserve the public `Host` header and route both `/mcp` and `/.well-known/oauth-protected-resource/mcp`. Enter the public `/mcp` URL and choose OAuth when adding the connection to ChatGPT.

Check discovery on your deployment, substituting its HTTPS origin:

```bash
curl -sS https://vault.example.com/.well-known/oauth-protected-resource/mcp
curl -i https://vault.example.com/mcp
```

Discovery returns the canonical resource, issuer and both scopes. The second command returns HTTP 401 and the metadata URI in its `WWW-Authenticate` header. A signed-in owner can list tools. A tool call requires that tool's scope. An insufficient grant returns an MCP tool error carrying the scope needed to relink the connection.

## Migrate from SSE

Set `MCP_TRANSPORT=streamable-http` and change remote clients from `/sse` to `/mcp`. The external provider now handles authorization, token exchange and client configuration. Remove `MCP_OAUTH_ENABLED`, `MCP_OAUTH_CLIENT_ID` and `MCP_OAUTH_CLIENT_SECRET` from the server environment and relink existing connections. Use separate deployments with their own owner, resource URL and mount for different private vaults.

Direct clients can still launch the same Python entry point over stdio. Set `VAULT_PATH` to the local vault directory:

```bash
MCP_TRANSPORT=stdio VAULT_PATH=/path/to/vault python -m app.mcp.server
```

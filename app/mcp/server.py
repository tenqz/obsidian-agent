"""Serve an Obsidian vault over local stdio or authenticated Streamable HTTP."""

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import uvicorn
from mcp import types
from mcp.server.auth.middleware.auth_context import AuthContextMiddleware, get_access_token
from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
from mcp.server.auth.provider import TokenVerifier
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.mcp.oauth import READ_SCOPE, WRITE_SCOPE, OAuthConfig, VaultTokenVerifier
from app.vault.service import VaultService


def _get_vault_service() -> VaultService:
    vault_path = os.getenv("VAULT_PATH", "/vault")
    if not Path(vault_path).exists():
        raise ValueError("vault path is not configured or does not exist")
    return VaultService(vault_path=vault_path)


def _safe_error_message(exc: Exception) -> str:
    # Avoid leaking absolute filesystem paths in error messages.
    if isinstance(exc, FileNotFoundError):
        return "path not found"
    if isinstance(exc, NotADirectoryError):
        return "path is not a directory"
    if isinstance(exc, IsADirectoryError):
        return "path is a directory"
    if isinstance(exc, ValueError):
        return str(exc)
    return "unexpected error"


def vault_ls(path: str) -> dict[str, Any]:
    """List directories and markdown files inside the vault.

    Args:
        path: Relative path inside vault (empty string for root)
    """
    svc = _get_vault_service()
    try:
        return {"entries": svc.ls(path=path)}
    except Exception as e:  # noqa: BLE001
        raise ValueError(_safe_error_message(e)) from None


def vault_read(path: str) -> dict[str, str]:
    """Read a markdown file inside the vault and return its content."""
    svc = _get_vault_service()
    try:
        return {"content": svc.read(path=path)}
    except Exception as e:  # noqa: BLE001
        raise ValueError(_safe_error_message(e)) from None


def vault_write(path: str, content: str) -> dict[str, bool]:
    """Create or overwrite a markdown file inside the vault."""
    svc = _get_vault_service()
    try:
        svc.write(path=path, content=content)
        return {"ok": True}
    except Exception as e:  # noqa: BLE001
        raise ValueError(_safe_error_message(e)) from None


def vault_glob(pattern: str) -> dict[str, list[str]]:
    """Find markdown files and directories matching a glob pattern.

    This tool allows LLM to work with sets of files efficiently, enabling
    comparison, aggregation, and coverage analysis without multiple ls calls.

    Args:
        pattern: Glob pattern relative to vault root. Supports:
            - "**/*.md" - all markdown files recursively

    Returns:
        Dictionary with "files" and "dirs" lists of relative paths.
    """
    svc = _get_vault_service()
    try:
        return svc.glob(pattern=pattern)
    except Exception as e:  # noqa: BLE001
        raise ValueError(_safe_error_message(e)) from None


def vault_tree() -> dict[str, Any]:
    """Get the complete directory tree structure of the vault.

    This tool provides a hierarchical view of the entire vault structure,
    making it easy for LLM to understand the organization and navigate
    the knowledge base.

    Returns:
        Nested dictionary structure representing the vault tree.
        Root node has name "root", path "", and type "dir".
        Each directory node contains a "children" list with subdirectories
        and markdown files.
    """
    svc = _get_vault_service()
    try:
        return svc.tree()
    except Exception as e:  # noqa: BLE001
        raise ValueError(_safe_error_message(e)) from None


def vault_search(query: str, case_sensitive: bool = False) -> dict[str, Any]:
    """Search for text in all markdown files within the vault.

    This tool enables full-text search across the entire vault, allowing LLM
    to find relevant notes based on content, not just filenames.

    Args:
        query: Text to search for in file contents.
        case_sensitive: If True, search is case-sensitive (default: False).

    Returns:
        Dictionary with "matches" list and "total_files" count.
        Each match contains:
        - "path": relative path to the file
        - "line": line number (1-based) where match was found
        - "content": the line content containing the match
    """
    svc = _get_vault_service()
    try:
        return svc.search(query=query, case_sensitive=case_sensitive)
    except Exception as e:  # noqa: BLE001
        raise ValueError(_safe_error_message(e)) from None


def vault_backlinks(path: str) -> dict[str, Any]:
    """Find notes that link to the given Markdown note, with matching lines."""
    try:
        return _get_vault_service().backlinks(path)
    except Exception as exc:
        raise ValueError(_safe_error_message(exc)) from None


def vault_find_by_tag(tag: str) -> dict[str, Any]:
    """Find notes with a tag or its nested tags in Markdown or frontmatter."""
    try:
        return _get_vault_service().find_by_tag(tag)
    except Exception as exc:
        raise ValueError(_safe_error_message(exc)) from None


TOOLS: dict[Callable[..., Any], str] = {
    vault_ls: READ_SCOPE,
    vault_read: READ_SCOPE,
    vault_write: WRITE_SCOPE,
    vault_glob: READ_SCOPE,
    vault_tree: READ_SCOPE,
    vault_search: READ_SCOPE,
    vault_backlinks: READ_SCOPE,
    vault_find_by_tag: READ_SCOPE,
}


def register_tools(server: FastMCP, config: OAuthConfig | None = None) -> None:
    for tool, scope in TOOLS.items():
        server.add_tool(
            tool,
            annotations=types.ToolAnnotations(
                readOnlyHint=scope == READ_SCOPE,
                destructiveHint=scope == WRITE_SCOPE,
                openWorldHint=False,
            ),
            meta={"securitySchemes": [{"type": "oauth2", "scopes": [scope]}]} if config else None,
        )


class RemoteVaultMCP(FastMCP):
    """Challenge the client before dispatch so scope errors retain MCP result metadata."""

    def __init__(self, config: OAuthConfig):
        authority = urlsplit(config.resource_url).netloc
        super().__init__(
            "ObsidianVaultAgent",
            stateless_http=True,
            json_response=True,
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=[authority],
                allowed_origins=[f"https://{authority}"],
            ),
        )
        self.config = config
        self.scopes = {tool.__name__: scope for tool, scope in TOOLS.items()}

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        scope = self.scopes[name]
        token = get_access_token()
        if token is None or scope not in token.scopes:
            challenge = (
                f'Bearer resource_metadata="{self.config.metadata_url}", scope="{scope}", '
                f'error="insufficient_scope", error_description="This tool requires {scope}."'
            )
            return types.CallToolResult(
                isError=True,
                content=[types.TextContent(type="text", text=f"This tool requires {scope}.")],
                _meta={"mcp/www_authenticate": [challenge]},
            )
        return await super().call_tool(name, arguments)


def create_http_app(config: OAuthConfig, verifier: TokenVerifier | None = None) -> Starlette:
    server = RemoteVaultMCP(config)
    register_tools(server, config)
    transport = server.streamable_http_app()

    async def resource_metadata(request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "resource": config.resource_url,
                "authorization_servers": [config.issuer_url],
                "scopes_supported": [READ_SCOPE, WRITE_SCOPE],
                "bearer_methods_supported": ["header"],
            }
        )

    protected = RequireAuthMiddleware(transport, [], AnyHttpUrl(config.metadata_url))
    return Starlette(
        routes=[
            Route(urlsplit(config.metadata_url).path, resource_metadata),
            Route("/mcp", protected),
        ],
        middleware=[
            Middleware(
                AuthenticationMiddleware,
                backend=BearerAuthBackend(verifier or VaultTokenVerifier(config)),
            ),
            Middleware(AuthContextMiddleware),
        ],
        lifespan=transport.router.lifespan_context,
    )


mcp = FastMCP("ObsidianVaultAgent")
register_tools(mcp)


def main() -> None:
    transport = os.getenv("MCP_TRANSPORT", "streamable-http")
    if transport == "stdio":
        mcp.run(transport="stdio")
        return
    if transport != "streamable-http":
        raise SystemExit("Set MCP_TRANSPORT to stdio or streamable-http. See docs/openai-auth.md.")
    app = create_http_app(OAuthConfig.from_env())
    uvicorn.run(
        app, host=os.getenv("MCP_HOST", "127.0.0.1"), port=int(os.getenv("MCP_PORT", "8001"))
    )


if __name__ == "__main__":
    main()

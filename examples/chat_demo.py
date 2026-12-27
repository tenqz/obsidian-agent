"""Run a local command chat against the real MCP server and a disposable vault."""

import argparse
import asyncio
import json
import re
import socket
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import uvicorn
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

HERE = Path(__file__).resolve().parent
CREATE = re.compile(r"create\s+(?:(?:a\s+)?note\s+(?:called|named)\s+)?(.+)", re.I)
READ = re.compile(r"read\s+(.+)", re.I)
FIND = re.compile(r"find\s+(?:notes\s+tagged\s+)?(#\S+)", re.I)
HELP = "Try “Create a note called Moon log”, “Add text to Moon log”, “Read Moon log” or “Find #astronomy”."


def note_path(name: str) -> str:
    title = name.strip()
    if len(title) > 1 and title[0] == title[-1] and title[0] in "\"'":
        title = title[1:-1].strip()
    if title.lower().endswith(".md"):
        title = title[:-3].rstrip()
    if not re.fullmatch(r"[\w][\w -]{0,79}", title) or re.fullmatch(
        r"CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]", title, re.I
    ):
        raise ValueError(
            "Use a note title of 1–80 letters, numbers, spaces, hyphens or underscores."
        )
    return title + ".md"


class CommandChat:
    def __init__(self, client: ClientSession) -> None:
        self.client = client
        self.selected: str | None = None
        self.lock = asyncio.Lock()

    async def call(self, tool: str, **arguments: str) -> dict[str, Any]:
        result = await self.client.call_tool(tool, arguments)
        if result.isError:
            raise ValueError(f"{tool} could not complete this request.")
        if result.structuredContent is None:
            raise RuntimeError(f"{tool} returned no structured result.")
        return result.structuredContent

    async def notes(self) -> list[str]:
        listing = await self.call("vault_ls", path="")
        return [entry["path"] for entry in listing["entries"] if entry["type"] == "file"]

    async def preview(self, path: str) -> dict[str, str]:
        result = await self.call("vault_read", path=path)
        return {"path": path, "content": result["content"]}

    async def state(self) -> dict[str, Any]:
        async with self.lock:
            return {
                "notes": await self.notes(),
                "preview": await self.preview(self.selected) if self.selected else None,
            }

    async def send(self, message: str) -> dict[str, Any]:
        text = message.strip()
        if not text or len(text) > 2000:
            raise ValueError("Enter a command of 1–2000 characters.")
        async with self.lock:
            notes = await self.notes()
            create = CREATE.fullmatch(text)
            read = READ.fullmatch(text)
            find = FIND.fullmatch(text)
            if find:
                result = await self.call("vault_find_by_tag", tag=find[1])
                files = result["files"]
                count = len(files)
                noun = "note" if count == 1 else "notes"
                return {
                    "reply": f"Found {count} {noun} tagged #{result['tag']}.",
                    "tool": "vault_find_by_tag",
                    "matches": files,
                    "notes": notes,
                    "preview": await self.preview(self.selected) if self.selected else None,
                }

            changed: str | None = None
            if create:
                path = note_path(create[1])
                if any(old.casefold() == path.casefold() for old in notes):
                    raise ValueError(f"{path} already exists. Use Add to update it.")
                changed = f"# {path[:-3]}\n"
                reply = f"Created {path}."
            elif read:
                requested = note_path(read[1])
                path = next((name for name in notes if name.casefold() == requested.casefold()), "")
                if not path:
                    raise ValueError(f"No note named {requested} in this demo vault.")
                reply = f"Opened {path}."
            elif text[:4].casefold() == "add ":
                body = text[4:].strip()
                # The longest existing note title wins, even when either argument contains "to".
                for path in sorted(notes, key=len, reverse=True):
                    suffix = re.search(
                        rf"\s+to\s+[\"']?{re.escape(path[:-3])}(?:\.md)?[\"']?\Z", body, re.I
                    )
                    if suffix and body[: suffix.start()].strip():
                        previous = await self.preview(path)
                        changed = (
                            previous["content"].rstrip("\n")
                            + "\n\n"
                            + body[: suffix.start()].strip()
                            + "\n"
                        )
                        break
                else:
                    raise ValueError(
                        "Use “Add text to Note title” with a note already in this demo vault."
                    )
                reply = f"Added text to {path}."
            else:
                raise ValueError(HELP)

            if changed is not None:
                written = await self.call("vault_write", path=path, content=changed)
                if written.get("ok") is not True:
                    raise RuntimeError("The vault did not confirm the write.")
            observed = await self.preview(path)
            if changed is not None and observed["content"] != changed:
                raise RuntimeError(
                    "The note read back from the vault differs from the submitted change."
                )
            self.selected = path
            return {
                "reply": reply,
                "tool": "vault_write" if changed is not None else "vault_read",
                "notes": await self.notes() if create else notes,
                "preview": observed,
            }


async def home(request: Request) -> FileResponse:
    return FileResponse(HERE / "chat_demo.html", headers={"Cache-Control": "no-store"})


async def state(request: Request) -> JSONResponse:
    chat: CommandChat = request.app.state.chat
    return JSONResponse(await chat.state(), headers={"Cache-Control": "no-store"})


async def chat_message(request: Request) -> JSONResponse:
    if request.headers.get("origin") not in (None, str(request.base_url).rstrip("/")):
        return JSONResponse({"error": "Use the chat at its local address."}, status_code=403)
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return JSONResponse({"error": "Send a JSON message."}, status_code=415)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 16384:
            return JSONResponse({"error": "The message is too long."}, status_code=413)
        body.extend(chunk)
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return JSONResponse({"error": "Send a JSON message."}, status_code=400)
    if not isinstance(data, dict) or not isinstance(data.get("message"), str):
        return JSONResponse({"error": "The message must be text."}, status_code=400)
    client: CommandChat = request.app.state.chat
    try:
        return JSONResponse(
            await client.send(data["message"]), headers={"Cache-Control": "no-store"}
        )
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


def create_app(port: int | None = None) -> Starlette:
    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        with TemporaryDirectory(prefix="obsidian-chat-demo-") as directory:
            server = StdioServerParameters(
                command=sys.executable,
                args=["-m", "app.mcp.server"],
                cwd=HERE.parent,
                env={"VAULT_PATH": directory, "MCP_TRANSPORT": "stdio", "PYTHONUTF8": "1"},
            )
            async with (
                stdio_client(server) as (reader, writer),
                ClientSession(reader, writer) as session,
            ):
                await session.initialize()
                app.state.chat = CommandChat(session)
                if port is not None:
                    print(f"Chat demo ready at http://127.0.0.1:{port}/", flush=True)
                yield

    return Starlette(
        lifespan=lifespan,
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])],
        routes=[
            Route("/", home),
            Route("/api/state", state),
            Route("/api/chat", chat_message, methods=["POST"]),
        ],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--port", type=int, default=8765, help="Local port (0 selects an available port)"
    )
    port = parser.parse_args().port
    if not 0 <= port <= 65535:
        parser.error("--port must be between 0 and 65535")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", port))
        listener.listen()
        address = listener.getsockname()
        config = uvicorn.Config(
            create_app(address[1]), host=address[0], port=address[1], log_level="warning"
        )
        uvicorn.Server(config).run(sockets=[listener])


if __name__ == "__main__":
    main()

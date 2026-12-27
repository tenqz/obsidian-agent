<h1 align="center">Obsidian MCP Server</h1>

Give an external language model access to the Markdown files in an Obsidian vault through MCP. The model can search your notes, read them for context, follow incoming wikilinks and save edits back to the files.

[![Lint](https://github.com/tenqz/obsidian-agent/actions/workflows/lint.yml/badge.svg)](https://github.com/tenqz/obsidian-agent/actions/workflows/lint.yml)
[![Tests](https://github.com/tenqz/obsidian-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/tenqz/obsidian-agent/actions/workflows/tests.yml)
[![MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

## Watch an LLM read and edit an Obsidian note

OpenAI Codex was asked, “What observing window do we have tonight? Add a short observing plan to the note.” The times were only in `Telescope night.md`. Codex found and read the file through this server, worked out a 75-minute window, wrote the plan and read the note back to verify it.

To try it, use Python 3.12+ in a virtual environment and a signed-in [OpenAI Codex CLI](https://developers.openai.com/codex/cli/). Run these commands from the repository root:

```bash
python -m pip install .
python examples/codex_vault.py
```

![A real Codex session reads Telescope night.md via MCP, finds the 20:45–22:00 window, and saves an observing plan to the file](docs/assets/codex-vault.gif)

The GIF shows the saved conversation in the official Codex terminal interface alongside the MCP calls and the Markdown on disk. The example creates a temporary vault, contacts OpenAI through your Codex login, then prints the file from disk. Pass your own question as an argument to `examples/codex_vault.py` to try a different request.

## Use your own vault

**Local clients.** Start the server over stdio and set `VAULT_PATH` to the directory you want to share. For a container, build the image from this checkout:

```bash
docker build -t obsidian-agent-mcp .
```

In the MCP client's configuration, replace `/absolute/path/to/vault` with that directory. The read-only mount below allows discovery and reading. Use a writable mount when you want the client to edit notes.

```json
{
  "mcpServers": {
    "obsidian-vault": {
      "command": "docker",
      "args": [
        "run", "--rm", "-i", "-e", "MCP_TRANSPORT=stdio",
        "-e", "VAULT_PATH=/vault", "-v", "/absolute/path/to/vault:/vault:ro",
        "obsidian-agent-mcp"
      ]
    }
  }
}
```

**ChatGPT and remote MCP clients.** Serve the Streamable HTTP endpoint at your public HTTPS URL ending in `/mcp`. Your OAuth provider signs users in and issues access tokens. The vault server publishes discovery metadata, checks the token and enforces the configured vault owner and scopes. Follow the [OpenAI connection and migration guide](docs/openai-auth.md) to register your client, set the resource audience and start the server.

To try the authentication flow offline, run `python examples/demo.py` with the same Python environment. [Watch the protocol walkthrough](docs/assets/demo.gif).

## Tools

All paths are relative to the vault you configured. The tools work with your existing Markdown and folder names.

| Tool | What it returns or changes |
| --- | --- |
| `vault_ls(path)` | Folders and Markdown files at a relative path. Use an empty string for the root. |
| `vault_tree()` | A nested view of the vault. |
| `vault_read(path)` | The contents of one Markdown file. |
| `vault_search(query, case_sensitive=False)` | Matching lines with their relative paths and line numbers. |
| `vault_glob(pattern)` | Files and directories matching a pattern such as `**/*.md`. |
| `vault_find_by_tag(tag)` | Paths of notes with a matching tag. A parent such as `astronomy` includes `astronomy/moons`. |
| `vault_backlinks(path)` | Notes and line numbers that link to the specified note with Obsidian wikilinks. |
| `vault_write(path, content)` | Creates a note or replaces its entire contents. |

For example, ask your client to find notes tagged `#astronomy`, then list the notes that link to one of the returned paths. The two-note demo uses the same calls.

## Development

```bash
poetry install
poetry run pytest
poetry run ruff check .
poetry run mypy app/
```

Docker equivalents and other project commands are listed by `make help`. Issues and pull requests are welcome. Released under the [MIT license](LICENSE).

## Maintainer

[Oleg Patsay](https://opatsay.com/) · [opatsay@gmail.com](mailto:opatsay@gmail.com)

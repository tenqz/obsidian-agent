"""Let a signed-in Codex CLI read and update a disposable Obsidian note through MCP."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

QUESTION = "What observing window do we have tonight? Add a short observing plan to the note."
NOTE = "Telescope night.md"
ORIGINAL = (
    "# Telescope night\n\n"
    "The roof opens at 20:30. Clouds arrive at 22:00. Allow 15 minutes to set up.\n"
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="?", default=QUESTION, help="A request in your own words")
    args = parser.parse_args()
    codex = shutil.which("codex")
    if not codex:
        parser.exit(2, "Install the OpenAI Codex CLI and run codex login first.\n")

    with TemporaryDirectory(prefix="obsidian-mcp-example-") as folder:
        workspace = Path(folder) / "workspace"
        vault = Path(folder) / "vault"
        workspace.mkdir()
        vault.mkdir()
        note = vault / NOTE
        note.write_text(ORIGINAL, encoding="utf-8")
        # The model's working directory and the MCP server's vault are separate.
        options = {
            "mcp_servers.obsidian.command": sys.executable,
            "mcp_servers.obsidian.args": ["-m", "app.mcp.server"],
            "mcp_servers.obsidian.cwd": str(Path(__file__).resolve().parents[1]),
            "mcp_servers.obsidian.env.VAULT_PATH": str(vault),
            "mcp_servers.obsidian.env.MCP_TRANSPORT": "stdio",
            "mcp_servers.obsidian.env.PYTHONUTF8": "1",
            "mcp_servers.obsidian.enabled_tools": [
                "vault_ls",
                "vault_glob",
                "vault_search",
                "vault_read",
                "vault_write",
            ],
            "mcp_servers.obsidian.required": True,
            "mcp_servers.obsidian.default_tools_approval_mode": "approve",
            f"projects.{json.dumps(str(workspace))}.trust_level": "trusted",
            "project_doc_max_bytes": 0,
            "developer_instructions": (
                "Use the obsidian MCP tools to answer from the notes. Preserve existing content "
                "when editing a note, then verify the edit using vault_read. Reply briefly."
            ),
        }
        command = [
            codex,
            "--no-daemon",
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "--no-read-memories",
            "--no-subagents",
            "--web-search",
            "disabled",
            "--disable",
            "shell_tool",
            "--disable",
            "apps",
            "--sandbox",
            "read-only",
        ]
        for feature in ["plugins", "computer_use", "browser_use", "shell_snapshot", "view_image"]:
            command.extend(["--disable", feature])
        for key, value in options.items():
            command.extend(["-c", f"{key}={json.dumps(value)}"])
        print(f"Before · {NOTE}\n{ORIGINAL}\nYou · {args.question}\n", flush=True)
        result = subprocess.run(
            [*command, "-"], input=args.question.encode("utf-8"), cwd=workspace, check=False
        )
        print(f"\nAfter · {NOTE}\n{note.read_text(encoding='utf-8')}", flush=True)
        return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())

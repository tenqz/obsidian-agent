"""Read Obsidian markup while keeping source line numbers for search results."""

import re
from collections.abc import Iterator

FENCE = re.compile(r"^(?: {0,3}>[ \t]?)* {0,3}(`{3,}|~{3,})(.*)$")
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)", re.DOTALL)
WIKILINK = re.compile(r"(?<!\\)\[\[([^\[\]\n]+)\]\]")


def frontmatter(lines: list[str]) -> tuple[str, int]:
    if lines and lines[0].lstrip("\ufeff").strip() == "---":
        for index, line in enumerate(lines[1:], 1):
            if line in ("---", "..."):
                return "\n".join(lines[1:index]), index + 1
    return "", 0


def prose(lines: list[str], start: int) -> Iterator[tuple[int, str]]:
    """Yield visible Markdown text, skipping frontmatter and code."""
    fence = ""
    visible = []
    for line in lines[start:]:
        marker = FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            visible.append("")
        elif marker:
            fence = marker[1]
            visible.append("")
        elif line.startswith(("    ", "\t")):
            visible.append("")
        else:
            visible.append(line)

    # Code spans can use several backticks and span adjacent lines. Keep their
    # newlines so matching links still refer to the original source location.
    masked = re.sub(
        r"[^\n]+(?:\n[^\n]+)*",
        lambda block: CODE_SPAN.sub(
            lambda span: " " + "\n" * span[0].count("\n"), block[0]
        ),
        "\n".join(visible),
    )
    yield from enumerate(masked.split("\n"), start + 1)

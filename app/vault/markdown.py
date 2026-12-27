"""Read Obsidian markup while keeping source line numbers for search results."""

import re
import unicodedata
from collections.abc import Iterator

import yaml

FENCE = re.compile(r"^(?: {0,3}>[ \t]?)* {0,3}(`{3,}|~{3,})(.*)$")
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)", re.DOTALL)
WIKILINK = re.compile(r"(?<!\\)\[\[([^\[\]\n]+)\]\]")
INLINE_HASH = re.compile(r"(?<![\w/#\\])#")
LINK_DESTINATION = re.compile(r"\]\([^)]*\)|https?://\S+", re.IGNORECASE)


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


def _tag_char(char: str) -> bool:
    return (
        char.isalnum() or char in "_-/" or char == "\u200d"
        or (not char.isascii() and unicodedata.category(char)[0] in "SM")
    )


def normalized_tag(value: str) -> str:
    tag = value.strip().removeprefix("#")
    if (not tag or tag.isdecimal() or not all(tag.split("/"))
            or not all(_tag_char(char) for char in tag)):
        raise ValueError("expected an Obsidian tag, optionally prefixed with #")
    return tag.casefold()


def note_tags(lines: list[str]) -> Iterator[str]:
    header, start = frontmatter(lines)
    if header:
        try:
            # BaseLoader keeps plain tag names such as 'yes' and 'on' as strings.
            properties = yaml.load(header, Loader=yaml.BaseLoader)
        except (yaml.YAMLError, RecursionError):
            properties = None
        if isinstance(properties, dict):
            raw = properties.get("tags", [])
            if isinstance(raw, str):
                raw = re.split(r"[,\s]+", raw)
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, str):
                        try:
                            yield normalized_tag(item)
                        except ValueError:
                            continue
    for _, line in prose(lines, start):
        text = LINK_DESTINATION.sub(" ", WIKILINK.sub(" ", line))
        for marker in INLINE_HASH.finditer(text):
            end = marker.end()
            while end < len(text) and _tag_char(text[end]):
                end += 1
            tag = text[marker.end():end]
            if tag and not tag.isdecimal() and all(tag.split("/")):
                yield tag.casefold()

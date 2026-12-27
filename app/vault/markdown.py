"""Read Obsidian markup while keeping source line numbers for search results."""

import re
import unicodedata
from collections.abc import Iterator

import yaml
from markdown_it import MarkdownIt
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

BLOCKS = MarkdownIt("commonmark").disable("inline")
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
    for token in BLOCKS.parse("\n".join(lines[start:])):
        # Paragraphs in nested lists are inline tokens. Fenced and indented
        # code blocks have their own token types, including inside list items.
        if token.type != "inline" or token.map is None:
            continue
        first, end = token.map
        block = "\n".join(lines[start + first:start + end])
        masked = CODE_SPAN.sub(lambda span: " " + "\n" * span[0].count("\n"), block)
        yield from enumerate(masked.split("\n"), start + first + 1)


def _property_links(header: str) -> Iterator[tuple[int, str]]:
    """Read linked text and list properties, using YAML marks to exclude comments."""
    try:
        root = yaml.compose(header, Loader=yaml.BaseLoader)
    except (yaml.YAMLError, RecursionError):
        return
    if not isinstance(root, MappingNode):
        return
    lines = header.splitlines()
    for key, value in root.value:
        if not isinstance(key, ScalarNode) or key.value in {"aliases", "tags", "cssclasses"}:
            continue
        values = value.value if isinstance(value, SequenceNode) else [value]
        for item in values:
            if not isinstance(item, ScalarNode) or "[[" not in item.value:
                continue
            start, end = item.start_mark, item.end_mark
            for index in range(start.line, min(end.line + 1, len(lines))):
                first = start.column if index == start.line else 0
                last = end.column if index == end.line else len(lines[index])
                for match in WIKILINK.finditer(lines[index][first:last]):
                    # The YAML header starts on the second physical line.
                    yield index + 2, match[1]


def wikilinks(lines: list[str]) -> Iterator[tuple[int, str]]:
    header, start = frontmatter(lines)
    if header:
        yield from _property_links(header)
    for number, line in prose(lines, start):
        for match in WIKILINK.finditer(line):
            yield number, match[1]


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

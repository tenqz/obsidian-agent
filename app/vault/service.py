from __future__ import annotations

import posixpath
from collections import defaultdict
from collections.abc import Iterator
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from app.vault.markdown import WIKILINK, frontmatter, normalized_tag, note_tags, prose


class VaultService:
    """Service layer for interacting with an Obsidian vault on disk.

    This class will be used by the HTTP API layer.
    """

    def __init__(self, vault_path: str) -> None:
        self.vault_path = vault_path

    def ls(self, path: str = "") -> list[dict[str, str]]:
        """List directories and markdown files inside the vault.

        Rules:
        - `path` must be a relative path inside the vault.
        - Hidden entries (starting with ".") are excluded.
        - Files are limited to `.md`. Directories are always included.

        Returns a list of items like:
        - {"type": "dir", "name": "Atlas", "path": "Atlas"}
        - {"type": "file", "name": "note.md", "path": "Atlas/note.md"}
        """
        base, target = self._resolve_inside_vault(path)
        self._ensure_dir(target)
        return self._list_dir(base=base, target=target)

    def read(self, path: str) -> str:
        """Read a markdown file inside the vault and return its content.

        Rules:
        - `path` must be a relative path inside the vault.
        - Hidden entries (any path component starting with ".") are excluded.
        - Only `.md` files are allowed.
        """
        if not path or not path.strip():
            raise ValueError("path must be non-empty")

        _, target = self._resolve_inside_vault(path)
        self._ensure_file(target)

        if not self._is_markdown(target):
            raise ValueError("only .md files are allowed")

        return target.read_text(encoding="utf-8")

    def write(self, path: str, content: str) -> None:
        """Write markdown content to a file inside the vault.

        Rules:
        - `path` must be a relative path inside the vault.
        - Hidden entries (any path component starting with ".") are excluded.
        - Only `.md` files are allowed.
        - Parent directories are created automatically.
        - Existing files are overwritten.
        """
        if not path or not path.strip():
            raise ValueError("path must be non-empty")

        _, target = self._resolve_inside_vault(path)

        if not self._is_markdown(target):
            raise ValueError("only .md files are allowed")

        if target.exists() and target.is_dir():
            raise IsADirectoryError(str(target))

        target.parent.mkdir(parents=True, exist_ok=True)

        target.write_text(content, encoding="utf-8")

    def _resolve_inside_vault(self, path: str) -> tuple[Path, Path]:
        """Return a visible path inside the vault without following links."""
        relative = Path(path)
        if relative.anchor:
            raise ValueError("path must be relative")
        if ".." in relative.parts:
            raise ValueError("path escapes vault root")
        if any(self._is_hidden(part) for part in relative.parts):
            raise ValueError("hidden paths are not allowed")

        base = Path(self.vault_path).resolve()
        target = base
        for part in relative.parts:
            target = target / part
            if target.is_symlink() or target.is_junction():
                raise ValueError("symbolic links are not allowed")
        if not target.resolve().is_relative_to(base):
            raise ValueError("path escapes vault root")
        return base, target

    def _entries(self, directory: Path) -> Iterator[Path]:
        for entry in directory.iterdir():
            if not (self._is_hidden(entry.name) or entry.is_symlink() or entry.is_junction()):
                yield entry

    def _markdown_files(self, directory: Path) -> Iterator[Path]:
        for entry in self._entries(directory):
            if entry.is_dir():
                yield from self._markdown_files(entry)
            elif self._is_markdown(entry) and entry.is_file():
                yield entry

    def backlinks(self, path: str) -> dict[str, Any]:
        """Find lines in other notes that link to a given vault-relative Markdown file."""
        if not path or not path.strip() or not Path(path).parts:
            raise ValueError("path must be non-empty")
        base, target = self._resolve_inside_vault(path)
        if not self._is_markdown(target):
            target = target.with_name(target.name + ".md")
            _, target = self._resolve_inside_vault(target.relative_to(base).as_posix())
        self._ensure_file(target)
        notes = sorted(self._markdown_files(base))
        paths: dict[str, list[Path]] = defaultdict(list)
        names: dict[str, list[Path]] = defaultdict(list)
        for note in notes:
            paths[note.relative_to(base).as_posix().casefold()].append(note)
            names[note.name.casefold()].append(note)

        def linked_note(source: Path, raw: str) -> Path | None:
            name = raw.partition("|")[0].partition("#")[0].strip()
            if not name or name.startswith("/") or "\\" in name:
                return None
            if not name.casefold().endswith(".md"):
                name += ".md"
            source_dir = source.parent.relative_to(base).as_posix()
            if name.startswith(("./", "../")):
                candidates = paths.get(posixpath.normpath(posixpath.join(source_dir, name)).casefold(), [])
            elif "/" in name:
                candidates = paths.get(name.casefold(), [])
                if not candidates:
                    suffix = "/" + name.casefold()
                    candidates = [
                        p for p in names.get(name.rsplit("/", 1)[-1].casefold(), [])
                        if p.relative_to(base).as_posix().casefold().endswith(suffix)
                    ]
            else:
                adjacent = posixpath.normpath(posixpath.join(source_dir, name)).casefold()
                candidates = paths.get(adjacent) or names.get(name.casefold(), [])
            return candidates[0] if len(candidates) == 1 else None

        matches: list[dict[str, Any]] = []
        for source in notes:
            if source == target:
                continue
            try:
                lines = source.read_text(encoding="utf-8").splitlines()
            except (UnicodeDecodeError, PermissionError, FileNotFoundError):
                continue
            _, start = frontmatter(lines)
            for number, line in prose(lines, start):
                if any(linked_note(source, m[1]) == target for m in WIKILINK.finditer(line)):
                    matches.append({
                        "path": source.relative_to(base).as_posix(),
                        "line": number,
                        "content": lines[number - 1].strip(),
                    })
        matches.sort(key=lambda hit: (hit["path"], hit["line"]))
        return {"path": target.relative_to(base).as_posix(), "matches": matches}

    def find_by_tag(self, tag: str) -> dict[str, Any]:
        """Find notes with a matching inline or YAML tag, including its descendants."""
        requested = normalized_tag(tag)
        prefix = requested + "/"
        base = Path(self.vault_path).resolve()
        files = []
        for note in self._markdown_files(base):
            try:
                lines = note.read_text(encoding="utf-8").splitlines()
            except (UnicodeDecodeError, PermissionError, FileNotFoundError):
                continue
            if any(value == requested or value.startswith(prefix) for value in note_tags(lines)):
                files.append(note.relative_to(base).as_posix())
        return {"tag": requested, "files": sorted(files)}

    def _ensure_dir(self, path: Path) -> None:
        """Ensure `path` exists and is a directory.

        Raises:
        - FileNotFoundError: if the path does not exist.
        - NotADirectoryError: if the path exists but is not a directory.
        """
        if not path.exists():
            raise FileNotFoundError(str(path))
        if not path.is_dir():
            raise NotADirectoryError(str(path))

    def _ensure_file(self, path: Path) -> None:
        """Ensure `path` exists and is a file.

        Raises:
        - FileNotFoundError: if the path does not exist.
        - IsADirectoryError: if the path exists but is not a file.
        """
        if not path.exists():
            raise FileNotFoundError(str(path))
        if not path.is_file():
            raise IsADirectoryError(str(path))

    def _is_hidden(self, name: str) -> bool:
        """Return True if an entry name is considered hidden."""
        return name.startswith(".")

    def _is_markdown(self, path: Path) -> bool:
        """Return True if a filesystem path has a `.md` extension."""
        return path.suffix.lower() == ".md"

    def _to_item(self, base: Path, entry: Path, type_: str) -> dict[str, str]:
        """Convert a filesystem entry to a serializable list item.

        `path` in the result is always POSIX-like and relative to the vault root.
        """
        return {"type": type_, "name": entry.name, "path": entry.relative_to(base).as_posix()}

    def glob(self, pattern: str) -> dict[str, list[str]]:
        """Find files and directories matching a glob pattern.

        Rules:
        - `pattern` must be a relative glob pattern inside the vault.
        - Hidden entries (any path component starting with ".") are excluded.
        - Files are limited to `.md`. Directories are included as-is.
        - Results are returned as relative paths from vault root.

        Examples:
        - "Atlas/Moons/**/*.md" - markdown files anywhere under Atlas/Moons
        - "Observations/scan-*.md" - markdown files matching a filename prefix
        - "**/*.md" - all markdown files recursively

        Returns:
            Dictionary with "files" and "dirs" lists of relative paths.
        """
        if not pattern or not pattern.strip():
            raise ValueError("pattern must be non-empty")

        pattern_path = Path(pattern)

        # Check that pattern doesn't escape the vault.
        if pattern_path.anchor or ".." in pattern_path.parts:
            raise ValueError("pattern must be relative and not escape vault")

        # Check that pattern doesn't contain hidden path components.
        pattern_parts = (p for p in pattern_path.parts if p not in (".", ".."))
        if any(self._is_hidden(part) for part in pattern_parts):
            raise ValueError("hidden paths are not allowed in pattern")

        base = Path(self.vault_path).resolve()

        def visit(directory: Path, parts: tuple[str, ...]) -> Iterator[Path]:
            if not parts:
                yield directory
                return
            component, *tail = parts
            rest = tuple(tail)
            if component == "**":
                yield from visit(directory, rest)
                for entry in self._entries(directory):
                    if entry.is_dir():
                        yield from visit(entry, parts)
                    elif not rest:
                        yield entry
                return
            for entry in self._entries(directory):
                if fnmatch(entry.name, component):
                    if not rest:
                        yield entry
                    elif entry.is_dir():
                        yield from visit(entry, rest)

        files: set[str] = set()
        dirs: set[str] = set()
        for entry in visit(base, pattern_path.parts):
            if entry == base:
                continue
            path = entry.relative_to(base).as_posix()
            if entry.is_dir():
                dirs.add(path)
            elif self._is_markdown(entry) and entry.is_file():
                files.add(path)
        return {"files": sorted(files), "dirs": sorted(dirs)}

    def _list_dir(self, *, base: Path, target: Path) -> list[dict[str, str]]:
        """List non-hidden subdirectories and markdown files in `target`.

        - Directories are included as-is.
        - Files are included only when they have a `.md` extension.
        - Entries are sorted by case-insensitive name for stable output.
        """
        items: list[dict[str, str]] = []

        for entry in sorted(self._entries(target), key=lambda p: p.name.lower()):
            if entry.is_dir():
                items.append(self._to_item(base, entry, "dir"))
                continue

            if entry.is_file() and self._is_markdown(entry):
                items.append(self._to_item(base, entry, "file"))

        return items

    def tree(self) -> dict[str, Any]:
        """Get the complete directory tree of the vault.

        Rules:
        - Returns nested structure starting from vault root.
        - Hidden entries (starting with ".") are excluded.
        - Files are limited to `.md`. Directories are included as-is.
        - Results are sorted by name (case-insensitive).

        Returns:
            Nested dictionary structure with "name", "path", "type", and "children" keys.
            Root node has name "root", path "", and type "dir".
        """
        base = Path(self.vault_path).resolve()
        return self._build_tree(base, base, "")

    def _build_tree(self, base: Path, current: Path, relative_path: str) -> dict[str, Any]:
        """Recursively build tree structure for a directory.

        Args:
            base: Absolute path to vault root.
            current: Current directory being processed.
            relative_path: Relative path from vault root to current directory.

        Returns:
            Dictionary with tree structure for current directory.
        """
        children: list[dict[str, Any]] = []

        # Get all entries in current directory
        entries = sorted(self._entries(current), key=lambda p: p.name.lower())

        for entry in entries:

            # Calculate relative path for this entry
            entry_relative = entry.relative_to(base).as_posix()

            if entry.is_dir():
                # Recursively build tree for subdirectory
                child_tree = self._build_tree(base, entry, entry_relative)
                children.append(child_tree)
            elif entry.is_file() and self._is_markdown(entry):
                # Add markdown file
                children.append(
                    {
                        "name": entry.name,
                        "path": entry_relative,
                        "type": "file",
                    }
                )

        # Build current node
        node: dict[str, Any] = {
            "name": current.name if relative_path else "root",
            "path": relative_path,
            "type": "dir",
        }

        if children:
            node["children"] = children

        return node

    def search(self, query: str, case_sensitive: bool = False) -> dict[str, Any]:
        """Search for text in all markdown files within the vault.

        Rules:
        - Searches recursively through all `.md` files.
        - Hidden files and directories are excluded.
        - Returns matches with file path, line number, and line content.
        - Results are sorted by file path and line number.

        Args:
            query: Text to search for.
            case_sensitive: If True, search is case-sensitive (default: False).

        Returns:
            Dictionary with "matches" list and "total_files" count.
            Each match contains "path", "line" (1-based), and "content".
        """
        if not query or not query.strip():
            raise ValueError("query must be non-empty")

        base = Path(self.vault_path).resolve()
        matches: list[dict[str, Any]] = []
        processed_files = 0

        # Recursively find all markdown files
        for file_path in self._markdown_files(base):
            relative_path = file_path.relative_to(base)

            try:
                # Read file content
                content = file_path.read_text(encoding="utf-8")
                lines = content.splitlines()
                processed_files += 1

                # Search in each line
                for line_num, line in enumerate(lines, start=1):
                    if case_sensitive:
                        found = query in line
                    else:
                        found = query.lower() in line.lower()

                    if found:
                        matches.append(
                            {
                                "path": relative_path.as_posix(),
                                "line": line_num,
                                "content": line.strip(),
                            }
                        )
            except (UnicodeDecodeError, PermissionError):
                # Skip files that can't be read
                continue

        # Sort by path and line number
        matches.sort(key=lambda m: (m["path"], m["line"]))

        return {
            "matches": matches,
            "total_files": processed_files,
        }


from pathlib import Path

import pytest

from app.vault.service import VaultService


def test_backlinks_preserve_lines_and_ignore_examples(tmp_path: Path) -> None:
    vault = VaultService(str(tmp_path))
    vault.write("Habitat/Reef.md", "# Reef")
    vault.write("Survey.md", "\n".join([
        "---", "description: sample", "---",
        "See [[Reef|habitat]] and ![[Habitat/Reef.md#Map]].",
        "A relative link: [[./Habitat/Reef#^sample]].",
        "A literal: `[[Reef]]`.", "~~~~md", "[[Reef]]", "~~~~", "    [[Reef]]",
        "\\[[Reef]]", "``example with ` and [[Reef]]``",
    ]))
    result = vault.backlinks("Habitat/Reef")
    assert result["path"] == "Habitat/Reef.md"
    assert [(hit["path"], hit["line"]) for hit in result["matches"]] == [
        ("Survey.md", 4), ("Survey.md", 5),
    ]
    assert result["matches"][0]["content"] == "See [[Reef|habitat]] and ![[Habitat/Reef.md#Map]]."


def test_duplicate_basenames_require_a_unique_destination(tmp_path: Path) -> None:
    vault = VaultService(str(tmp_path))
    vault.write("North/Pool.md", "")
    vault.write("South/Pool.md", "")
    vault.write("North/Creek.md", "[[Pool]]")
    vault.write("Chart.md", "[[Pool]]\n[[South/Pool|south basin]]")
    (tmp_path / ".drafts").mkdir()
    (tmp_path / ".drafts" / "Private.md").write_text("[[South/Pool]]", encoding="utf-8")
    assert [m["path"] for m in vault.backlinks("North/Pool.md")["matches"]] == ["North/Creek.md"]
    assert vault.backlinks("South/Pool.md")["matches"] == [
        {"path": "Chart.md", "line": 2, "content": "[[South/Pool|south basin]]"},
    ]
    with pytest.raises(FileNotFoundError):
        vault.backlinks("Missing.md")


def test_backlinks_in_properties_tables_and_lists(tmp_path: Path) -> None:
    vault = VaultService(str(tmp_path))
    vault.write("Estuary/Reed.md", "# Reed")
    lines = [
        "---", "related: '[[Estuary/Reed]]'",
        'plants: ["[[Reed|plant]]", "[[Reed]]"]', "notes:",
        '  - "[[Reed#Stem]]"  # [[Reed]]', '  - "example" # [[Reed]]', "---",
        "| Plant |", "| --- |", r"| [[Estuary/Reed\|marsh reed]] |", "",
        "- Survey", "    - [[Reed]]", "",
        "          [[Reed]]", "", "    - More examples", "", "      ```md",
        "      [[Reed]]", "      ```",
    ]
    vault.write("Field sheet.md", "\n".join(lines))
    assert vault.backlinks("Estuary/Reed.md")["matches"] == [
        {"path": "Field sheet.md", "line": n, "content": lines[n - 1].strip()}
        for n in (2, 3, 5, 10, 13)
    ]

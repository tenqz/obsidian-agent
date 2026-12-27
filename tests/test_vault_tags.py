from pathlib import Path

import pytest

from app.vault.service import VaultService


def test_search_tags_in_yaml_and_prose(tmp_path: Path) -> None:
    vault = VaultService(str(tmp_path))
    vault.write("Beds/Rose.md", "---\ntags: [Garden/Flowers, '🌿', yes]\n---\n#garden/flowers")
    vault.write("Pond.md", "---\ntags:\n  - garden/water\n  - '#пруд'\n---\n")
    vault.write("Tools.md", "#garden-tools and #garden_tools, both on a shelf.")
    vault.write("Glasshouse.md", "---\ntags: garden/indoor, tools\n---\n")
    vault.write("Path.md", "A #Garden path.\n\n#GARDEN")
    (tmp_path / ".drafts").mkdir()
    (tmp_path / ".drafts" / "Sketch.md").write_text("#garden", encoding="utf-8")

    assert vault.find_by_tag("#GARDEN") == {
        "tag": "garden", "files": ["Beds/Rose.md", "Glasshouse.md", "Path.md", "Pond.md"],
    }
    assert vault.find_by_tag("garden/flowers")["files"] == ["Beds/Rose.md"]
    assert vault.find_by_tag("🌿")["files"] == ["Beds/Rose.md"]
    assert vault.find_by_tag("#ПРУД")["files"] == ["Pond.md"]
    assert vault.find_by_tag("yes")["files"] == ["Beds/Rose.md"]


def test_search_ignores_code_and_heading_references(tmp_path: Path) -> None:
    vault = VaultService(str(tmp_path))
    vault.write("Examples.md", "\n".join([
        "---", "description: '#reference'", "---", "[[Example#reference]]",
        "See [heading](#reference) and https://example.org/#reference.",
        "``example `#reference` continues", "#reference``",
        "```markdown", "#reference", "```", "    #reference", "\\#reference",
    ]))
    vault.write("Live.md", "# Heading\n\nA real #reference!")
    assert vault.find_by_tag("reference")["files"] == ["Live.md"]
    for invalid in ["", "#", "#1984", "two words", "a//b"]:
        with pytest.raises(ValueError):
            vault.find_by_tag(invalid)


def test_tags_in_list_items_and_their_code_blocks(tmp_path: Path) -> None:
    vault = VaultService(str(tmp_path))
    vault.write("Greenhouse.md", "\n".join([
        "- Beds", "    - Seed tray #nursery/herbs", "      Continued #plants", "",
        "          #example_code", "", "    - Another tray", "",
        "      ```md", "      #example_code", "      ```",
    ]))
    assert vault.find_by_tag("nursery")["files"] == ["Greenhouse.md"]
    assert vault.find_by_tag("plants")["files"] == ["Greenhouse.md"]
    assert vault.find_by_tag("example_code")["files"] == []

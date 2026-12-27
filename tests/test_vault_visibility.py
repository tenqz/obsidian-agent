from pathlib import Path

import pytest

from app.vault.service import VaultService


def test_listings_visit_physical_notes_once(tmp_path: Path) -> None:
    folder = tmp_path / "Exhibit"
    folder.mkdir()
    note = folder / "Orbit.md"
    note.write_text("Orbit", encoding="utf-8")
    try:
        (tmp_path / "Alias.md").symlink_to(note)
        (tmp_path / "Shortcut").symlink_to(folder, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable on this filesystem")

    service = VaultService(str(tmp_path))
    assert [entry["path"] for entry in service.ls()] == ["Exhibit"]
    assert service.glob("**/*") == {"files": ["Exhibit/Orbit.md"], "dirs": ["Exhibit"]}
    assert [entry["path"] for entry in service.tree()["children"]] == ["Exhibit"]
    assert [hit["path"] for hit in service.search("Orbit")["matches"]] == ["Exhibit/Orbit.md"]
    with pytest.raises(ValueError):
        service.read("Alias.md")


def test_hidden_directory_cannot_be_listed_directly(tmp_path: Path) -> None:
    (tmp_path / ".drafts").mkdir()
    with pytest.raises(ValueError):
        VaultService(str(tmp_path)).ls(".drafts")

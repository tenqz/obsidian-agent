import asyncio
from pathlib import Path

import httpx
import pytest

from examples.chat_demo import create_app


@pytest.mark.asyncio
async def test_chat_edits_a_disposable_vault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A configured vault takes no part in this demo. All records below are synthetic.
    (tmp_path / "Separate.md").write_text("Separate fixture", encoding="utf-8")
    monkeypatch.setenv("VAULT_PATH", str(tmp_path))
    app = create_app()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client,
    ):

        async def send(message: str) -> httpx.Response:
            return await client.post("/api/chat", json={"message": message})

        assert (await client.get("/api/state")).json() == {"notes": [], "preview": None}
        created = (await send("Create a note called Guide to Europa")).json()
        assert created["notes"] == ["Guide to Europa.md"]
        assert created["preview"] == {
            "path": "Guide to Europa.md",
            "content": "# Guide to Europa\n",
        }
        assert created["tool"] == "vault_write"
        assert (await send("Create Guide to Europa")).status_code == 400
        updates = await asyncio.gather(
            send("Add Europa belongs to Jupiter. #astronomy/moons to Guide to Europa"),
            send("Add Surface ice to guide to europa.md"),
        )
        assert all(response.status_code == 200 for response in updates)
        read = (await send("Read Guide to Europa")).json()
        assert read["tool"] == "vault_read"
        assert sorted(read["preview"]["content"].strip().split("\n\n")[1:]) == [
            "Europa belongs to Jupiter. #astronomy/moons",
            "Surface ice",
        ]
        found = (await send("Find #astronomy")).json()
        assert found["tool"] == "vault_find_by_tag" and found["matches"] == ["Guide to Europa.md"]
        assert found["preview"] == read["preview"]
        assert (await send("Add something to A missing note")).status_code == 400

    next_app = create_app()
    async with (
        next_app.router.lifespan_context(next_app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=next_app), base_url="http://127.0.0.1"
        ) as client,
    ):
        assert (await client.get("/api/state")).json() == {"notes": [], "preview": None}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Separate.md"]

"""Explicit, chat-scoped preferences do not become global semantic memories."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.consolidation import Consolidator
from app.core.context_engine import ContextEngine, ContextRequestData
from app.core.tenancy import as_user
from app.main import create_app
from app.memory.canonical import CanonicalLedger
from app.memory.embeddings import HashingEmbedder
from app.memory.manager import MemoryManager
from app.memory.preferences import COLLECTION, PreferenceInput
from app.memory.sqlite_store import SQLiteRecordStore
from app.memory.vectors import LocalVectorStore
from app.schemas import MemoryType, utcnow

PAYLOAD = {"key": "Currency", "value": "EUR", "project_id": "budget", "confirmed": True}


@pytest.mark.asyncio
async def test_preference_scope_restart_and_consolidation(tmp_path, settings, bus):
    path = tmp_path / "memory.sqlite"

    def open_manager():
        return MemoryManager(
            store=SQLiteRecordStore(path), vectors=LocalVectorStore(), embedder=HashingEmbedder(), bus=bus
        )

    memory = open_manager()

    async def prompt(project_id):
        engine = ContextEngine(
            memory=memory,
            store=memory.store,
            bus=bus,
            settings=settings,
            canonical=CanonicalLedger(memory.store),
        )
        bundle = await engine.build(ContextRequestData(message="Quote a price", conversation_id=project_id))
        return bundle.as_prompt_context()

    async def consolidate():
        ledger = CanonicalLedger(memory.store, promote_after=1)
        report = await Consolidator(memory=memory, canonical=ledger, settings=settings, identity=None).run()
        assert report.scanned == 0 and not await ledger.active()

    try:
        data = PreferenceInput(**PAYLOAD)
        with as_user("alice"):
            row = await memory.preferences.save(data)
            assert "Currency: EUR" in await prompt("budget")
            assert (await memory.preferences.list())[0].last_used_at
            assert "EUR" not in await prompt("expenses")
            assert "EUR" not in await prompt("")
            assert not await memory.preferences.forget("expenses", row.id)
            with pytest.raises(LookupError):
                await memory.preferences.save(data.model_copy(update={"project_id": "expenses"}), row.id)
            assert await memory.vectors.count() == 0
            assert not await memory.recall("Currency EUR")
            await consolidate()
        with as_user("bob"):
            assert not await memory.preferences.list()
            assert "EUR" not in await prompt("budget")
            with pytest.raises(LookupError):
                await memory.preferences.save(data, row.id)
            assert not await memory.preferences.forget("budget", row.id)
        with as_user("alice"):
            corrected = await memory.preferences.save(data.model_copy(update={"value": "GBP"}), row.id)
            assert not corrected.last_used_at
            await memory.store.close()
            memory = open_manager()
            await consolidate()
            context = await prompt("budget")
            assert "GBP" in context and "EUR" not in context
            assert await memory.preferences.forget("budget", row.id)
            await memory.store.close()
            memory = open_manager()
            await consolidate()
            context = await prompt("budget")
            assert "GBP" not in context and "EUR" not in context
            assert not await memory.preferences.list()
    finally:
        await memory.store.close()


@pytest.mark.asyncio
async def test_expired_preferences_and_agent_writes(services):
    memory = services.memory
    with pytest.raises(ValueError):
        await memory.remember("Currency: EUR", type=MemoryType.PREFERENCE, source="agent")
    row = await memory.preferences.save(PreferenceInput(**PAYLOAD))
    await memory.store.update(
        COLLECTION, row.id, {"expires_at": (utcnow() - timedelta(minutes=1)).isoformat()}
    )
    assert not await memory.preferences.recall("budget")
    maintenance = Consolidator(memory=memory, canonical=None, identity=None, settings=services.settings)
    await maintenance.run(dry_run=True)
    assert await memory.store.get(COLLECTION, row.id)
    await maintenance.run()
    assert not await memory.store.get(COLLECTION, row.id)


def test_preference_api_confirmation_and_correction(settings):
    url = "/memory/preferences"
    with TestClient(create_app(settings)) as client:
        for patch in (
            {"confirmed": False},
            {"source": "web"},
            {"user_id": "bob"},
            {"project_id": " "},
            {"expires_at": "2001-01-01T00:00:00Z"},
        ):
            assert client.post(url, json=PAYLOAD | patch).status_code == 422
        row = client.post(url, json=PAYLOAD).json()
        assert row["source"] == "user-confirmed"
        assert client.post(url, json=PAYLOAD | {"key": "currency"}).status_code == 422
        assert not client.get(url, params={"project_id": "elsewhere"}).json()
        audit = "/memory/recall"
        assert not client.get(audit, params={"q": "currency"}).json()
        assert not client.get(audit, params={"q": "currency", "project_id": "other"}).json()
        params = {"q": "currency", "project_id": "budget"}
        hit = client.get(audit, params=params).json()[0]
        assert hit["components"] == {"confirmed": 1, "project_match": 1}
        assert not client.get(url).json()[0]["last_used_at"]
        item = f"{url}/{row['id']}"
        assert client.put(item, json=PAYLOAD | {"value": "GBP"}).json()["value"] == "GBP"
        assert client.delete(item, params={"project_id": "budget"}).status_code == 200
        assert not client.get(url).json()
        assert not client.get(audit, params=params).json()
        assert client.put(item, json=PAYLOAD).status_code == 404

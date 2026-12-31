"""Explicit preferences live outside semantic memory, canonical facts and working notes.

The desktop's project boundary is a conversation. No inferred scope or global fallback:
a caller without a conversation can never inject a preference. Only the management API
can write these records; neither the memory tool nor consolidation has a write path.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, field_validator

from app.core.tenancy import current_user_id
from app.memory.store import RecordStore
from app.schemas import MemoryHit, MemoryRecord, MemoryType, new_id, utcnow

COLLECTION = "confirmed_preferences"
MAX_PER_PROJECT = 6


class PreferenceInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    project_id: str = Field(min_length=1, max_length=200)
    key: str = Field(min_length=1, max_length=60)
    value: str = Field(min_length=1, max_length=240)
    expires_at: AwareDatetime | None = None
    confirmed: StrictBool

    @field_validator("confirmed")
    @classmethod
    def require_confirmation(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Confirm this preference before saving it.")
        return value

    @field_validator("key", "value", "project_id")
    @classmethod
    def single_line(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("Use a single line of text.")
        return value


class Preference(BaseModel):
    id: str = Field(default_factory=lambda: new_id("pref"))
    user_id: str
    project_id: str
    key: str
    value: str
    expires_at: AwareDatetime | None
    source: Literal["user-confirmed"] = "user-confirmed"
    updated_at: AwareDatetime = Field(default_factory=utcnow)
    last_used_at: AwareDatetime | None = None

    def hit(self) -> MemoryHit:
        return MemoryHit(
            memory=MemoryRecord(
                id=self.id,
                user_id=self.user_id,
                type=MemoryType.PREFERENCE,
                content=f"{self.key}: {self.value} (user-confirmed for this chat only)",
                source=self.source,
                created_at=self.updated_at,
                updated_at=self.updated_at,
            ),
            score=1.0,
            components={"confirmed": 1.0, "project_match": 1.0},
        )


class PreferenceBook:
    def __init__(self, store: RecordStore) -> None:
        self.store = store
        # SQLiteRecordStore.update is read + upsert. Serialize with forget so a late
        # usage stamp cannot recreate a removed record or revert a correction.
        self._lock = asyncio.Lock()

    async def _active(self, project_id: str | None) -> list[Preference]:
        now = utcnow()
        owner = current_user_id.get()
        docs = await self.store.all(COLLECTION, limit=10_000)
        rows = [
            Preference.model_validate(doc)
            for doc in docs
            if doc.get("user_id") == owner and (project_id is None or doc.get("project_id") == project_id)
        ]
        return sorted(
            (row for row in rows if not row.expires_at or row.expires_at > now),
            key=lambda row: row.updated_at,
            reverse=True,
        )

    async def list(self, project_id: str | None = None) -> list[Preference]:
        async with self._lock:
            return await self._active(project_id)

    async def save(self, data: PreferenceInput, preference_id: str | None = None) -> Preference:
        async with self._lock:
            if data.expires_at and data.expires_at <= utcnow():
                raise ValueError("Choose a future expiry date.")
            rows = await self._active(data.project_id)
            row = Preference(user_id=current_user_id.get(), **data.model_dump(exclude={"confirmed"}))
            if preference_id is not None:
                if not any(item.id == preference_id for item in rows):
                    raise LookupError("Preference no longer available.")
                row.id = preference_id
            elif len(rows) >= MAX_PER_PROJECT:
                raise ValueError(f"Keep up to {MAX_PER_PROJECT} preferences per chat.")
            if any(item.id != row.id and item.key.casefold() == row.key.casefold() for item in rows):
                raise ValueError("Already saved for this chat. Choose Correct to change it.")
            await self.store.insert(COLLECTION, row.model_dump(mode="json"))
            return row

    async def forget(self, project_id: str, preference_id: str) -> bool:
        async with self._lock:
            doc = await self.store.get(COLLECTION, preference_id)
            if not doc or doc.get("user_id") != current_user_id.get() or doc.get("project_id") != project_id:
                return False
            return await self.store.delete(COLLECTION, preference_id)

    async def recall(self, project_id: str, *, mark_used: bool = False) -> list[MemoryHit]:
        if not project_id:
            return []
        async with self._lock:
            rows = await self._active(project_id)
            if mark_used and rows:
                stamp = utcnow().isoformat()
                await self.store.update_many(COLLECTION, {row.id: {"last_used_at": stamp} for row in rows})
            return [row.hit() for row in rows]

    async def purge_expired(self) -> int:
        async with self._lock:
            now = datetime.now(UTC)
            return await self.store.delete_many(
                COLLECTION,
                lambda doc: (
                    doc.get("user_id") == current_user_id.get()
                    and bool(doc.get("expires_at"))
                    and datetime.fromisoformat(doc["expires_at"]) <= now
                ),
            )

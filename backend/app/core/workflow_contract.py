"""Versioned workflow metadata for scheduled and reusable automations."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite


@dataclass(frozen=True)
class WorkflowContract:
    """A safe, resumable workflow envelope around an existing automation prompt."""

    version: int = 1
    name: str = ""
    owner_id: str = "local"
    approval_required: bool = True
    idempotency_key: str = ""
    timeout_seconds: int = 900
    max_retries: int = 1
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "name": self.name,
            "owner_id": self.owner_id,
            "approval_required": self.approval_required,
            "idempotency_key": self.idempotency_key,
            "timeout_seconds": self.timeout_seconds,
            "max_retries": self.max_retries,
            "metadata": dict(self.metadata),
        }


def reviewed_workflow(
    *,
    owner: str,
    name: str,
    prompt: str,
    schedule: str,
    source_id: str,
    folder: str,
    allowed_paths: list[Path],
) -> WorkflowContract:
    """Bind editable instructions, not previous actions, credentials or approval decisions."""
    metadata: dict[str, Any] = {"source_id": source_id, "folder": folder}
    if bool(folder) != ("{{folder}}" in prompt):
        raise ValueError("Use {{folder}} in the instructions and specify its folder.")
    if folder:
        try:
            path = Path(folder).expanduser()
            if not path.is_absolute():
                raise ValueError("Choose an absolute folder path.")
            target = path.resolve(strict=True)
            if not any(target.is_relative_to(root) for root in allowed_paths) or not target.is_dir():
                raise ValueError("Choose a directory within an allowed workspace.")
            info = target.stat()
        except (OSError, RuntimeError) as exc:
            raise ValueError("The selected folder is unavailable.") from exc
        metadata.update(target=str(target), device=info.st_dev, inode=info.st_ino)
    scope = [owner, name, prompt, schedule, metadata]
    key = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
    return WorkflowContract(
        owner_id=owner,
        name=name,
        idempotency_key=key,
        max_retries=0,
        metadata=metadata,
    )


def render_prompt(prompt: str, workflow: dict[str, Any], occurrence: datetime) -> str:
    return prompt.replace("{{date}}", occurrence.date().isoformat()).replace(
        "{{folder}}", workflow["metadata"].get("target", "")
    )


async def claim_occurrence(
    data_dir: Path,
    owner: str,
    workflow_id: str,
    version: int,
    occurrence: datetime,
) -> bool:
    """Commit before dispatch. A crash after dispatch must never replay an uncertain write.

    Jobs coalesce, so an older occurrence is also stale. One row per workflow version bounds
    ledger growth and a conditional SQLite write arbitrates between overlapping schedulers.
    """
    stamp = occurrence.astimezone(UTC).isoformat(timespec="microseconds")
    async with aiosqlite.connect(data_dir / "schedule_claims.sqlite3") as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS claims (
                owner TEXT, workflow TEXT, version INTEGER, occurrence TEXT NOT NULL,
                PRIMARY KEY (owner, workflow, version)
            )
        """)
        cursor = await db.execute(
            """
            INSERT INTO claims VALUES (?, ?, ?, ?)
            ON CONFLICT(owner, workflow, version) DO UPDATE SET occurrence=excluded.occurrence
            WHERE excluded.occurrence > claims.occurrence
        """,
            (owner, workflow_id, version, stamp),
        )
        await db.commit()
        return cursor.rowcount == 1

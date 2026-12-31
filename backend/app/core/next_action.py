"""Conservative recovery: refresh only an already permitted, read-only observation."""

from __future__ import annotations

import hashlib
import json
import re

from app.schemas import ActionSpec, ExecutionResult, Goal, TaskRecord

IDEMPOTENT_TOOLS = frozenset(
    {
        "fs_list",
        "fs_read",
        "document_read",
        "table_ops",
        "browser_read",
        "browser_snapshot",
        "screen_capture",
        "tavily_search",
    }
)
STALE = re.compile(r"\bstale\b|page (?:has )?changed|snapshot expired|detached from", re.I)
AMBIGUOUS = re.compile(r"ambiguous|multiple matches|more than one|uncertain target", re.I)


def fingerprint(action: ActionSpec) -> str:
    # Canonical JSON distinguishes booleans, numbers and strings. Never log raw inputs here.
    data = json.dumps([action.tool, action.params], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def budget_error(task: TaskRecord) -> str:
    goal = task.goal or Goal()
    if len(task.attempts) >= min(12, goal.max_actions):
        return "Action budget exhausted. Review completed steps before continuing."
    # Do not charge time spent parked for approval or waiting for the user.
    elapsed = sum(
        max(0, (item.finished_at - item.started_at).total_seconds())
        for item in task.attempts
        if item.finished_at
    )
    if elapsed >= min(300, goal.active_seconds):
        return "Active execution budget exhausted. Review completed steps before continuing."
    return ""


def should_refresh(task: TaskRecord, result: ExecutionResult, *, transient: bool) -> bool:
    if result.tool not in IDEMPOTENT_TOOLS or result.side_effects or budget_error(task):
        return False
    if sum(item.recovery for item in task.attempts) >= min(2, (task.goal or Goal()).max_replans):
        return False
    error = result.error or ""
    if AMBIGUOUS.search(error):
        return False
    return transient or (result.tool in {"browser_read", "browser_snapshot"} and bool(STALE.search(error)))


def target_stamp(action: ActionSpec) -> str:
    """Bind a reviewed write to a path and the file identity, without storing contents."""
    from pathlib import Path

    if action.tool != "fs_write" or not action.params.get("path"):
        return ""
    path = Path(str(action.params["path"])).expanduser()
    try:
        resolved = path.resolve()
        try:
            stat = resolved.stat()
        except FileNotFoundError:
            identity = "new"
        else:
            identity = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
        return hashlib.sha256(json.dumps([str(resolved), identity]).encode()).hexdigest()
    except (OSError, RuntimeError, ValueError):
        return "unavailable"

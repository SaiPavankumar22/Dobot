"""Reviewed routines: no recorded steps, no inherited consent, no duplicate dispatch."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from apscheduler.triggers.date import DateTrigger
from fastapi import HTTPException

from app.api.automations import (
    RoutineConfirmation,
    RoutineDraft,
    preview_routine,
    schedule_routine,
)
from app.core.scheduler import Scheduler
from app.core.tenancy import as_user, current_user_id
from app.core.workflow_contract import claim_occurrence
from app.schemas import TaskRecord, TaskStatus

pytestmark = pytest.mark.asyncio


async def draft_for(services, folder, status=TaskStatus.COMPLETED):
    source = TaskRecord(title="Weekly comparison", description="Compare quotes", status=status)
    await services.store.insert("tasks", source.model_dump(mode="json"))
    return RoutineDraft(
        name=source.title,
        prompt="Compare quotes in {{folder}} for {{date}}. Draft only.",
        source_id=source.id,
        schedule="0 9 * * fri",
        folder=str(folder),
    )


async def confirm(services, draft):
    preview = await preview_routine(draft, services)
    return await schedule_routine(
        RoutineConfirmation(**draft.model_dump(), review_id=preview.review_id),
        services,
    )


async def test_preview_is_read_only_and_must_match_confirmation(services, workspace):
    draft = await draft_for(services, workspace)
    preview = await preview_routine(draft, services)
    assert len(set(preview.next_runs)) == 3
    assert all(run.weekday() == 4 and run.hour == 9 for run in preview.next_runs)
    assert str(workspace) in preview.instructions
    assert str(preview.next_runs[0].date()) in preview.instructions
    assert not await services.scheduler.list()
    changed = draft.model_copy(update={"prompt": "Send {{folder}}"})
    with pytest.raises(HTTPException) as error:
        await schedule_routine(
            RoutineConfirmation(**changed.model_dump(), review_id=preview.review_id), services
        )
    assert error.value.status_code == 409
    assert not await services.scheduler.list()


async def test_unfinished_task_cannot_be_repeated(services, workspace):
    draft = await draft_for(services, workspace, TaskStatus.WAITING_APPROVAL)
    with pytest.raises(HTTPException) as error:
        await preview_routine(draft, services)
    assert error.value.status_code == 422


async def test_claim_survives_restart_and_uncertain_dispatch(services, workspace):
    scheduler = services.scheduler
    draft = await draft_for(services, workspace)
    with as_user("owner"):
        record = await confirm(services, draft)
    due = record.next_run_at
    calls = []

    async def dispatch(prompt, automation_id):
        calls.append((current_user_id.get(), prompt, automation_id))
        raise RuntimeError("unknown whether draft saved")

    scheduler.runner = dispatch
    await scheduler._fire(record.id, record.prompt, due)
    restarted = Scheduler(store=scheduler.store, runner=dispatch, settings=scheduler.settings)
    await restarted._fire(record.id, record.prompt, due.astimezone(UTC))
    assert calls == [("owner", f"Compare quotes in {workspace} for {due.date()}. Draft only.", record.id)]
    await restarted._fire(record.id, record.prompt, due + timedelta(days=7))
    assert len(calls) == 2
    assert (await scheduler.get(record.id)).run_count == 2


async def test_folder_replacement_pauses_and_restart_stays_off(services, workspace):
    scheduler = services.scheduler
    scheduler.runner = AsyncMock()
    record = await confirm(services, await draft_for(services, workspace))
    workspace.rename(workspace.with_name("moved"))
    workspace.mkdir()
    await scheduler._fire(record.id, record.prompt, record.next_run_at)
    paused = await scheduler.get(record.id)
    assert paused.status == "paused" and paused.next_run_at is None
    assert await scheduler._restore() == 0
    await scheduler._fire(record.id, record.prompt, record.next_run_at)
    scheduler.runner.assert_not_awaited()
    with pytest.raises(ValueError):
        await scheduler.run_now(record.id)


async def test_atomic_claim_is_scoped_to_owner_and_version(tmp_path):
    due = datetime.now(UTC)
    attempts = await asyncio.gather(*(claim_occurrence(tmp_path, "a", "routine", 1, due) for _ in range(4)))
    assert sum(attempts) == 1
    assert await claim_occurrence(tmp_path, "b", "routine", 1, due)
    assert await claim_occurrence(tmp_path, "a", "routine", 2, due)
    assert not await claim_occurrence(tmp_path, "a", "routine", 1, due - timedelta(minutes=1))


async def test_live_executor_uses_exact_trigger_time(services):
    scheduler = services.scheduler
    record = await scheduler.create_automation(name="probe", schedule="0 9 * * fri", prompt="hello")
    delivered = asyncio.Event()

    async def dispatch(*args):
        delivered.set()

    scheduler.runner = AsyncMock(side_effect=dispatch)
    due = datetime.now(UTC) + timedelta(milliseconds=100)
    scheduler._scheduler.add_job(
        scheduler._fire, trigger=DateTrigger(run_date=due), args=[record.id, record.prompt]
    )
    await asyncio.wait_for(delivered.wait(), timeout=3)
    assert not await claim_occurrence(scheduler.settings.data_dir, record.user_id, record.id, 1, due)
    scheduler.runner.assert_awaited_once()


async def test_confirmation_retry_cannot_duplicate_or_reenable(services, workspace):
    draft = await draft_for(services, workspace)
    first, second = await asyncio.gather(confirm(services, draft), confirm(services, draft))
    assert first.id == second.id
    assert len(await services.scheduler.list()) == 1
    await services.scheduler.set_status(first.id, "paused")
    with pytest.raises(HTTPException) as error:
        await confirm(services, draft)
    assert error.value.status_code == 409
    assert (await services.scheduler.get(first.id)).status == "paused"


async def test_changed_instructions_cannot_be_resumed_without_review(services, workspace):
    scheduler = services.scheduler
    record = await confirm(services, await draft_for(services, workspace))
    scheduler.runner = AsyncMock()
    await scheduler.store.update("automations", record.id, {"prompt": "Use a different folder"})
    await scheduler._fire(record.id, record.prompt, record.next_run_at)
    scheduler.runner.assert_not_awaited()
    assert (await scheduler.get(record.id)).status == "paused"
    with pytest.raises(ValueError):
        await scheduler.set_status(record.id, "active")

"""Interrupted writes and edited approvals in the isolated local workspace."""

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.api.tasks import resume_task, run_task
from app.schemas import ActionSpec, ChatRequest, Plan, PlanStep, TaskStatus


def plan_write(services, monkeypatch, path):
    action = ActionSpec(tool="fs_write", params={"path": str(path), "content": "one output"})
    monkeypatch.setattr(
        services.planner, "plan", AsyncMock(return_value=Plan(steps=[PlanStep(action=action)]))
    )


@pytest.mark.asyncio
async def test_interrupted_after_write_before_ack(services, tmp_path, monkeypatch):
    path = tmp_path / "out.csv"
    plan_write(services, monkeypatch, path)
    writer = services.registry.require("fs_write")
    write = writer.run
    ids = []

    async def interrupted(params, ctx):
        ids.append(ctx.task_id)
        before = await services.store.get("tasks", ctx.task_id)
        assert before["attempts"][0]["outcome"] == "dispatching"
        assert before["attempts"][0]["step_id"] == before["steps"][0]["id"]
        assert (await write(params, ctx)).ok
        raise RuntimeError("simulated process interruption")

    monkeypatch.setattr(writer, "run", interrupted)
    with pytest.raises(RuntimeError, match="simulated process interruption"):
        await services.orchestrator.submit(ChatRequest(message="Save the CSV"))
    await services._recover_interrupted_tasks()
    await services._recover_interrupted_tasks()
    doc = await services.store.get("tasks", ids[0])
    assert doc["status"] == "RECOVERY_REQUIRED"
    assert doc["attempts"][0]["outcome"] == "unknown"
    for endpoint in (run_task, resume_task):
        with pytest.raises(HTTPException) as error:
            await endpoint(ids[0], services)
        assert error.value.status_code == 409
    assert path.read_text() == "one output"
    assert len(ids) == 1


@pytest.mark.asyncio
async def test_edited_write_needs_new_consent_and_cannot_replay(services, tmp_path, monkeypatch):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    plan_write(services, monkeypatch, first)
    services.settings.require_write_approval = True
    orchestrator = services.orchestrator
    initial = await orchestrator.submit(ChatRequest(message="Save the CSV"))
    assert initial.status is TaskStatus.WAITING_APPROVAL, initial.answer
    approval_id = initial.approvals[0].id
    changed = await orchestrator.handle_approval(approval_id, "edit", edits={"path": str(second)})
    assert changed.status is TaskStatus.WAITING_APPROVAL
    assert not first.exists() and not second.exists()
    assert await orchestrator.handle_approval(approval_id, "approve") is None
    current = changed.approvals[0]
    assert current.payload["params"]["path"] == str(second)
    done = await orchestrator.handle_approval(current.id, "approve")
    assert done.status is TaskStatus.COMPLETED, done.answer
    assert second.read_text() == "one output"
    assert await orchestrator.handle_approval(current.id, "approve") is None
    doc = await services.store.get("tasks", initial.task_id)
    assert len(doc["attempts"]) == 1
    assert doc["attempts"][0]["approval_id"] == current.id
    assert doc["receipt"]["status"] == "verified"


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["reject", "cancel"])
async def test_new_file_at_reviewed_path_invalidates_approval(services, tmp_path, monkeypatch, stop):
    target = tmp_path / "target.csv"
    plan_write(services, monkeypatch, target)
    services.settings.require_write_approval = True
    orch = services.orchestrator
    initial = await orch.submit(ChatRequest(message="Save the CSV"))
    target.write_text("fixture from another editor")
    revised = await orch.handle_approval(initial.approvals[0].id, "approve")
    assert revised.status is TaskStatus.WAITING_APPROVAL
    second = revised.approvals[0].id
    if stop == "reject":
        await orch.handle_approval(second, "reject")
    else:
        await orch.kill(initial.task_id)
    assert await orch.handle_approval(second, "approve") is None
    assert not await services.approvals.pending()
    doc = await services.store.get("tasks", initial.task_id)
    assert not doc["attempts"] and target.read_text() == "fixture from another editor"


@pytest.mark.asyncio
async def test_pending_manual_task_claimed_once(services):
    import asyncio

    from app.schemas import TaskRecord

    task = TaskRecord(title="hello", source="manual")
    await services.store.insert("tasks", task.model_dump(mode="json"))
    first, second = await asyncio.gather(*(services.orchestrator.start_pending(task.id) for _ in range(2)))
    assert first and first.id == task.id
    assert second is None
    await asyncio.gather(*services.orchestrator._background_tasks)
    doc = await services.store.get("tasks", task.id)
    assert doc["status"] == "COMPLETED"

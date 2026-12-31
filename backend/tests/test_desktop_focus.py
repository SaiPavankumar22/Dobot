import asyncio
from types import SimpleNamespace

from app.schemas import Attempt, Receipt, TaskRecord, TaskStatus
from app.tools.base import ToolContext
from app.tools.computer import ComputerTypeTool


async def test_foreground_is_exclusive_and_title_is_not_typing_evidence(settings):
    busy, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def run(action, params):
        calls.append(action)
        busy.set()
        await release.wait()
        return {"ok": True, "evidence": {"foreground_window": "Notepad"}}

    ctx = ToolContext(settings=settings, hermes=SimpleNamespace(available=True, computer_action=run))
    tool = ComputerTypeTool()
    params = {"text": "hello", "app": "Notepad"}
    task = asyncio.create_task(tool.run(params, ctx))
    try:
        await asyncio.wait_for(busy.wait(), timeout=2)
        blocked = await asyncio.wait_for(tool.run(params, ctx), timeout=1)
        assert not blocked.ok and "busy" in blocked.error
    finally:
        release.set()
        result = await task
    assert calls == ["type"]
    assert not (await tool.verify(params, result, ctx)).verified


async def test_startup_distinguishes_unconfirmed_effects(services):
    for state in [TaskStatus.IN_PROGRESS, TaskStatus.PAUSED, TaskStatus.WAITING_APPROVAL]:
        task = TaskRecord(status=state, receipt=Receipt(status="partial"))
        task.attempts.append(Attempt(task_id=task.id, step_id="s", tool="fs_write", fingerprint="x"))
        await services.store.insert("tasks", task.model_dump(mode="json"))
        await services._recover_interrupted_tasks()
        actual = TaskRecord.model_validate(await services.store.get("tasks", task.id))
        if state == TaskStatus.WAITING_APPROVAL:
            assert actual == task
        else:
            assert actual.status == TaskStatus.RECOVERY_REQUIRED
            assert actual.attempts[0].outcome == "unknown"
            assert actual.receipt.status == "unknown"


async def test_windows_target_requires_stable_control_and_idle_user(monkeypatch):
    from dataclasses import replace

    from app.tools import foreground as fg

    target = fg.Focus(10, 7, 11, "notepad", 500)
    for changed in (
        replace(target, pid=9),
        replace(target, control=12),
        replace(target, last_input=501),
        None,
    ):
        readings = iter([target, changed])
        monkeypatch.setattr(fg, "foreground", lambda readings=readings: next(readings))
        assert await fg.stable_target("Notepad.exe") is None
    monkeypatch.setattr(fg, "foreground", lambda: target)
    assert await fg.stable_target("notepad") == target
    assert await fg.stable_target("other") is None


async def test_local_file_tools_do_not_imply_desktop_control(services):
    assert not (await services.capabilities())["hermes"]["available"]
    assert not await services.planner._runtime_available()

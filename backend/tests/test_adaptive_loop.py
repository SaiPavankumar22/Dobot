"""Offline tests of both lifecycle drivers. Browser and planner never leave the fixture."""

from unittest.mock import AsyncMock

import pytest

from app.core.next_action import should_refresh
from app.schemas import ActionSpec, ChatRequest, ExecutionResult, Plan, PlanStep, TaskRecord, TaskStatus


@pytest.mark.asyncio
@pytest.mark.parametrize("graph", [False, True])
@pytest.mark.parametrize("failure", ["stale snapshot", "ambiguous target", "stale repeated"])
async def test_observe_only_recovery(services, graph, failure, monkeypatch):
    if graph:
        pytest.importorskip("langgraph.graph")
    services.settings.langgraph_enabled = graph
    services.settings.orchestration_engine_langgraph = graph
    monkeypatch.setattr("app.core.orchestrator.RETRY_DELAY_SECONDS", 0)
    step = PlanStep(action=ActionSpec(tool="browser_read", params={"url": "https://example.com"}))
    monkeypatch.setattr(services.planner, "plan", AsyncMock(return_value=Plan(steps=[step])))
    failed = ExecutionResult(tool="browser_read", ok=False, error=failure)
    fresh = ExecutionResult(tool="browser_read", ok=True, output={"status": 200, "text": "updated"})
    run = AsyncMock(side_effect=[failed, failed if failure == "stale repeated" else fresh])
    monkeypatch.setattr(services.registry.require("browser_read"), "run", run)
    response = await services.orchestrator.submit(ChatRequest(message="Read https://example.com"))
    doc = await services.store.get("tasks", response.task_id)
    assert len(doc["attempts"]) == run.await_count, response.answer
    if failure == "ambiguous target":
        assert response.status is TaskStatus.WAITING_USER
        assert run.await_count == 1
    else:
        assert run.await_count == 2, response.answer
        assert doc["attempts"][1]["recovery"]
        assert doc["attempts"][0]["fingerprint"] == doc["attempts"][1]["fingerprint"]
        if failure == "stale repeated":
            assert response.status is TaskStatus.FAILED
        else:
            assert response.status is TaskStatus.COMPLETED
            assert doc["receipt"]["status"] == "verified"


@pytest.mark.parametrize(
    "tool", ["browser_click", "browser_navigate", "fs_write", "app_open", "message_send"]
)
def test_no_mutation_retry(tool):
    result = ExecutionResult(tool=tool, ok=False, error="stale snapshot, timeout")
    assert not should_refresh(TaskRecord(), result, transient=True)


@pytest.mark.asyncio
async def test_refreshed_page_requires_review_before_write(services, monkeypatch, tmp_path):
    path = tmp_path / "review.txt"
    monkeypatch.setattr("app.core.orchestrator.RETRY_DELAY_SECONDS", 0)
    read = PlanStep(action=ActionSpec(tool="browser_read", params={"url": "https://example.com"}))
    save = PlanStep(action=ActionSpec(tool="fs_write", params={"path": str(path), "content": "old value"}))
    monkeypatch.setattr(services.planner, "plan", AsyncMock(return_value=Plan(steps=[read, save])))
    run = AsyncMock(
        side_effect=[
            ExecutionResult(tool="browser_read", ok=True, output={"stale": True}),
            ExecutionResult(tool="browser_read", ok=True, output={"status": 200, "text": "new value"}),
        ]
    )
    monkeypatch.setattr(services.registry.require("browser_read"), "run", run)
    response = await services.orchestrator.submit(ChatRequest(message="Read the page and save a note"))
    assert response.status is TaskStatus.WAITING_APPROVAL, response.answer
    assert run.await_count == 2 and not path.exists()
    await services.orchestrator.handle_approval(response.approvals[0].id, "reject")
    assert not path.exists()

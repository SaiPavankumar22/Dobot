"""Receipts must distinguish local artifacts, missing outputs and actual delivery."""

from unittest.mock import AsyncMock

import pytest

from app.core.verifier import Verifier
from app.schemas import ActionSpec, ChatRequest, Goal, Plan, PlanStep, StepStatus, TaskRecord, TaskStatus
from app.tools.registry import default_registry


def test_legacy_task_and_missing_csv(tmp_path):
    legacy = TaskRecord.model_validate({"title": "old task"})
    assert legacy.goal is None and legacy.receipt is None and not legacy.attempts
    missing = tmp_path / "missing.csv"
    step = PlanStep(
        action=ActionSpec(tool="fs_write", params={"path": str(missing)}),
        status=StepStatus.COMPLETED,
        verification={"verified": True, "checks": [{"name": "content_matches", "passed": True}]},
        result={"output": {"path": str(missing)}},
    )
    passed = PlanStep(
        action=ActionSpec(tool="table_ops"),
        status=StepStatus.COMPLETED,
        verification={"verified": True, "checks": [{"name": "table_recomputed", "passed": True}]},
    )
    receipt = Verifier.receipt_for([passed, step], TaskStatus.COMPLETED, Goal(outputs=["rows", str(missing)]))
    assert receipt.status == "partial"
    assert receipt.missing == [str(missing)]


@pytest.mark.parametrize(
    "prompt, expected",
    [
        ("draft a note", "draft"),
        ("Draft and send this", "delivery"),
        ("send my draft", "delivery"),
        ("Compare these. Don’t send it.", "draft"),
    ],
)
def test_draft_goal_is_not_a_delivery_goal(prompt, expected):
    step = PlanStep(action=ActionSpec(tool="message_send"))
    assert Verifier(default_registry()).goal_for([step], prompt, "").outputs == [expected]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "request_text, expected", [("Draft a note", "verified"), ("Send the note", "partial")]
)
async def test_draft_cannot_prove_delivery(services, monkeypatch, request_text, expected):
    step = PlanStep(action=ActionSpec(tool="message_send", params={"body": "fixture", "draft_only": True}))
    monkeypatch.setattr(services.planner, "plan", AsyncMock(return_value=Plan(steps=[step])))
    first = await services.orchestrator.submit(ChatRequest(message=request_text))
    assert first.status is TaskStatus.WAITING_APPROVAL, first.answer
    done = await services.orchestrator.handle_approval(first.approvals[0].id, "approve")
    doc = await services.store.get("tasks", first.task_id)
    assert doc["receipt"]["status"] == expected, done.answer
    assert doc["receipt"]["outputs"][0]["detail"] == "Draft saved; not sent"
    if expected == "partial":
        assert done.status is TaskStatus.FAILED
        assert doc["receipt"]["missing"] == ["delivery"]


@pytest.mark.asyncio
async def test_only_verified_table_binds_before_gate(services, monkeypatch, tmp_path):
    path = tmp_path / "rows.csv"
    table = PlanStep(
        action=ActionSpec(
            tool="table_ops",
            params={
                "operation": "extract",
                "columns": ["title"],
                "rows": [{"title": "Test item"}],
                "source": "fixture",
            },
        )
    )
    save = PlanStep(
        action=ActionSpec(
            tool="fs_write",
            params={
                "content": "{{previous.table_ops.csv}}",
                "path": str(path),
                "overwrite": True,
            },
        )
    )
    monkeypatch.setattr(services.planner, "plan", AsyncMock(return_value=Plan(steps=[table, save])))
    first = await services.orchestrator.submit(ChatRequest(message="Save these rows as CSV"))
    assert first.status is TaskStatus.WAITING_APPROVAL, first.answer
    assert not path.exists()
    params = first.approvals[0].payload["params"]
    assert "Test item" in params["content"] and params["overwrite"] is False
    done = await services.orchestrator.handle_approval(first.approvals[0].id, "approve")
    assert done.status is TaskStatus.COMPLETED, done.answer
    assert path.read_bytes() == params["content"].encode()
    doc = await services.store.get("tasks", first.task_id)
    assert doc["receipt"]["status"] == "verified"
    assert [a["tool"] for a in doc["attempts"]] == ["table_ops", "fs_write"]


def test_omitted_csv_cannot_pass_on_read_checks():
    verifier = Verifier(default_registry())
    goal = verifier.goal_for([], "Export a CSV", "")
    receipt = verifier.receipt_for([], TaskStatus.COMPLETED, goal)
    assert receipt.status != "verified" and receipt.missing == ["CSV file"]


@pytest.mark.asyncio
async def test_unbound_csv_stops_without_writing(services, monkeypatch, tmp_path):
    target = tmp_path / "absent.csv"
    action = ActionSpec(
        tool="fs_write", params={"path": str(target), "content": "{{previous.table_ops.csv}}"}
    )
    monkeypatch.setattr(
        services.planner, "plan", AsyncMock(return_value=Plan(steps=[PlanStep(action=action)]))
    )
    result = await services.orchestrator.submit(ChatRequest(message="Export a CSV"))
    assert result.status is TaskStatus.FAILED
    assert "No verified table rows" in result.answer
    doc = await services.store.get("tasks", result.task_id)
    assert doc["receipt"]["status"] == "blocked"
    assert not target.exists() and not doc["attempts"]

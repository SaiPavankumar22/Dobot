"""Only allow a bounded computation and approved output from verified read observations."""

import csv
from unittest.mock import AsyncMock, PropertyMock

import pytest

from app.agents.nemotron import ModelResponse
from app.schemas import ActionSpec, ChatRequest, Plan, PlanStep, TaskStatus


def action(name, **params):
    return PlanStep(action=ActionSpec(tool=name, params=params))


@pytest.mark.parametrize("graph", [True, False])
async def test_compare_then_review_csv(services, tmp_path, monkeypatch, graph):
    services.settings.orchestration_engine_langgraph = graph
    source = tmp_path / "quotes.csv"
    data = "id,price\nA,19\nB,12\n"
    source.write_text(data)
    target = tmp_path / "sorted.csv"
    first = Plan(steps=[action("fs_read", path=str(source))])
    next_plan = Plan(
        steps=[
            action("table_ops", operation="rank", rows=data, source="quotes.csv", columns=["price"]),
            action("fs_write", path=str(target), content="{{previous.table_ops.csv}}"),
        ]
    )
    planner = AsyncMock(side_effect=[first, next_plan])
    monkeypatch.setattr(services.planner, "plan", planner)
    monkeypatch.setattr(type(services.reasoner), "available", PropertyMock(return_value=True))
    monkeypatch.setattr(
        services.reasoner, "chat", AsyncMock(return_value=ModelResponse(content="summary", model="fixture"))
    )
    response = await services.orchestrator.submit(
        ChatRequest(message="Rank quotes by price and export a CSV")
    )
    assert planner.await_count == 2, response.answer
    assert "A,19" in planner.call_args.kwargs["extra_instruction"]
    assert response.status == TaskStatus.WAITING_APPROVAL and not target.exists()
    done = await services.orchestrator.handle_approval(response.approvals[0].id, "approve")
    assert done.status == TaskStatus.COMPLETED, done.answer
    with target.open(newline="") as stream:
        assert [(row["id"], row["rank"]) for row in csv.DictReader(stream)] == [("B", "1"), ("A", "2")]
    assert source.read_text() == data


def test_followup_refuses_unrelated_actions_and_invented_sources():
    from app.core.table_followup import grounded_plan

    data = {"input.csv": {"text": "id,price\nA,3\n"}}
    table = action(
        "table_ops", operation="rank", rows="id,price\nB,9\n", source="input.csv", columns=["price"]
    )
    assert (
        grounded_plan(Plan(steps=[table]), data, "rank").steps[0].action.params["rows"]
        == data["input.csv"]["text"]
    )
    for extra in [action("message_send"), action("fs_write", path="x.csv", content="arbitrary")]:
        assert grounded_plan(Plan(steps=[table, extra]), data, "rank and export csv") is None
    table.action.params["source"] = "unread.csv"
    assert grounded_plan(Plan(steps=[table]), data, "rank") is None

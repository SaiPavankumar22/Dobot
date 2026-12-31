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


async def test_web_quotes_budget_export_and_separate_draft_approval(services, tmp_path, monkeypatch):
    budget = tmp_path / "budget.csv"
    budget.write_text("currency,cap\nUSD,500\n")
    output = tmp_path / "shortlist.csv"
    names = ["A", "B", "C"]
    urls = [f"https://example.com/{name}" for name in names]
    rows = [
        dict(id=name, source=url, price=price, shipping=10, currency="USD")
        for name, url, price in zip(names, urls, [480, 450, 510], strict=True)
    ]
    fetch = AsyncMock(
        side_effect=[
            {"url": r["source"], "status": 200, "text": f"{r['id']} USD {r['price']} plus shipping 10"}
            for r in rows
        ]
    )
    monkeypatch.setattr(services.browser, "fetch", fetch)
    first = Plan(
        steps=[*(action("browser_read", url=url) for url in urls), action("fs_read", path=str(budget))]
    )
    second = Plan(
        steps=[
            action(
                "table_ops",
                operation="rank",
                rows=rows,
                columns=["price", "shipping"],
                currency="USD",
                reference="USE_SOURCE",
                reference_source="budget.csv",
                shared_limit=True,
                reference_column="cap",
            ),
            action("fs_write", path=str(output), content="{{previous.table_ops.csv}}"),
        ]
    )
    monkeypatch.setattr(services.planner, "plan", AsyncMock(side_effect=[first, second]))
    monkeypatch.setattr(type(services.reasoner), "available", PropertyMock(return_value=True))
    monkeypatch.setattr(
        services.reasoner, "chat", AsyncMock(return_value=ModelResponse(content="ok", model="fixture"))
    )
    request = ChatRequest(message="Compare these offers, save a CSV and draft a note. Don't send it.")
    review = await services.orchestrator.submit(request)
    assert review.status == TaskStatus.WAITING_APPROVAL, review.answer
    note = await services.orchestrator.handle_approval(review.approvals[0].id, "approve")
    assert output.is_file() and note.status == TaskStatus.WAITING_APPROVAL, note.answer
    params = note.approvals[0].payload["params"]
    assert params["draft_only"] and not params.get("to") and "460 USD" in params["body"]
    assert not list(services.settings.state_dir.glob("drafts/*.md"))
    done = await services.orchestrator.handle_approval(note.approvals[0].id, "approve")
    assert done.status == TaskStatus.COMPLETED, done.answer
    (draft,) = services.settings.state_dir.glob("drafts/*.md")
    assert "https://example.com/B" in draft.read_text() and fetch.await_count == 3
    assert "https://example.com/C" not in output.read_text()

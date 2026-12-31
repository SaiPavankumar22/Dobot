"""Local fixtures only: no providers, live pages, personal files or outbound messages."""

import csv
import io
from copy import deepcopy
from pathlib import Path

import pytest

from app.agents.nemotron import Reasoner
from app.core.planner import Planner
from app.schemas import ContextBundle, RiskLevel
from app.tools.base import ToolContext
from app.tools.registry import default_registry
from app.tools.table_ops import MAX_ROWS, calculate


def _row(key, price, shipping):
    return {
        "name": key,
        "price": price,
        "shipping": shipping,
        "currency": "USD",
        "source": f"https://{key}.example.test",
        "observed_at": "2026-02-01T10:11:12Z",
    }


def _rank(*rows):
    return dict(
        operation="rank",
        key="name",
        columns=["price", "shipping"],
        rows=list(rows),
        currency="USD",
        reference="currency,cap\nUSD,500",
        reference_column="cap",
        reference_source="budget.csv",
        shared_limit=True,
    )


async def test_ranked_shortlist_exact_totals_and_verification(settings):
    params = _rank(_row("c", "499.90", "0.10"), _row("a", "499.99", 1), _row("b", "9.90", "0.11"))
    original = deepcopy(params)
    tool = default_registry().require("table_ops")
    assert tool.risk_floor == RiskLevel.LOW and not tool.proactive_ok
    ctx = ToolContext(settings=settings)
    result = await tool.run(params, ctx)
    assert result.ok and not result.side_effects and params == original
    assert (await tool.verify(params, result, ctx)).verified
    output = result.output
    assert [(r["name"], r["rank"], r["calculated_total"]) for r in output["rows"]] == [
        ("b", 1, "10.01"),
        ("c", 2, "500.00"),
    ]
    assert not output["issues"]
    assert output["excluded"][0]["status"] == "Above maximum"
    saved = list(csv.DictReader(io.StringIO(output["csv"])))
    assert [r["name"] for r in saved] == ["b", "c"]
    assert saved[0]["source"] == "https://b.example.test"
    assert saved[0]["observed_at"] == "2026-02-01T10:11:12Z"
    assert saved[0]["reference_source"] == "budget.csv#row=2"
    output["rows"].reverse()
    assert not (await tool.verify(params, result, ctx)).verified


@pytest.mark.parametrize(
    "change",
    [
        {"price": None},
        {"shipping": "unknown"},
        {"currency": "EUR"},
        {"source": ""},
        {"observed_at": "2026-01-01"},
        {"price": "NaN"},
        {"shipping": "1e50"},
    ],
)
def test_unknown_is_not_zero_or_eligible(change):
    output = calculate(_rank({**_row("one", 50, 10), **change}))
    assert output["issues"] and not output["rows"] and not output["csv"]


def test_changed_price_is_not_silently_chosen():
    output = calculate(_rank(_row("x", 50, 1), _row("x", 55, 1), _row("y", 80, 2)))
    assert [r["name"] for r in output["rows"]] == ["y"]
    assert len(output["issues"]) == 2
    assert all("duplicate" in row["status"] for row in output["issues"])


def test_reconcile_both_directions_with_exact_invoice_ids():
    output = calculate(
        dict(
            operation="reconcile",
            columns=["net", "tax"],
            rows=[
                {"id": "01", "net": "4.90", "tax": "0.10", "source": "one.pdf [page 2]"},
                {"id": "02", "net": "6", "tax": "0.01", "source": "two.pdf [page 1]"},
                {"id": "1", "net": "4", "tax": 0, "source": "three.pdf [page 1]"},
            ],
            reference=[
                {"id": "01", "amount": 5, "source": "ledger.xlsx [Sheet!C1]"},
                {"id": "02", "amount": 6, "source": "ledger.xlsx [Sheet!C2]"},
                {"id": "04", "amount": 8, "source": "ledger.xlsx [Sheet!C3]"},
            ],
        )
    )
    assert [r["id"] for r in output["rows"]] == ["01"]
    assert [r["status"] for r in output["issues"]] == [
        "Amount mismatch",
        "Missing reference",
        "Unmatched reference",
    ]
    mismatch = output["issues"][0]
    assert mismatch["difference"] == "0.01" and mismatch["reference_source"].endswith("[Sheet!C2]")
    assert len(list(csv.DictReader(io.StringIO(output["csv"])))) == 4


def test_extract_projects_only_requested_fields_and_escapes_spreadsheet_cells():
    output = calculate(
        dict(
            operation="extract",
            columns=["owner", "action"],
            rows=[
                {
                    "owner": "Casey",
                    "action": "\t=2+2",
                    "private": "omit",
                    "source": "notes.docx [paragraph 7]",
                },
                {"owner": None, "action": "Review", "source": "notes.docx [paragraph 8]"},
            ],
        )
    )
    assert output["issues"][0]["status"] == "Missing required field"
    assert list(csv.DictReader(io.StringIO(output["csv"]))) == [
        {"owner": "Casey", "action": "'\t=2+2", "source": "notes.docx [paragraph 7]"}
    ]


@pytest.mark.parametrize(
    "rows",
    [
        "id,id\nx,y",
        "id,x\n1,2,3",
        [{"id": "x"}] * (MAX_ROWS + 1),
        "x" * 97000,
        [{"x": ["nested"]}],
        [{"x": True}],
    ],
)
async def test_reject_malformed_and_oversize_input(settings, rows):
    tool = default_registry().require("table_ops")
    result = await tool.run(
        dict(operation="extract", columns=["id"], rows=rows), ToolContext(settings=settings)
    )
    assert not result.ok


async def test_local_draft_only_is_unique_and_verified_by_contents(settings):
    ctx = ToolContext(settings=settings)
    tool = default_registry().require("message_send")
    assert tool.risk_floor == RiskLevel.HIGH
    params = {"body": "Please review.\nThanks!", "draft_only": True}
    first = await tool.run(params, ctx)
    second = await tool.run({**params, "body": "Second"}, ctx)
    assert first.ok and second.ok and first.output["sent"] is False
    assert first.output["draft_path"] != second.output["draft_path"]
    assert (await tool.verify(params, first, ctx)).verified
    assert not (await tool.verify({**params, "to": "other@example.test"}, first, ctx)).verified
    Path(first.output["draft_path"]).write_text("Changed after saving")
    assert not (await tool.verify(params, first, ctx)).verified
    delivery = {"to": "test@example.test", "body": "Not delivered"}
    result = await tool.run(delivery, ctx)
    assert result.output["sent"] is False and not (await tool.verify(delivery, result, ctx)).verified
    assert not (await tool.run({**params, "subject": "line\nTo: another"}, ctx)).ok


def test_planner_runtime_and_offline_privacy(settings):
    planner = Planner(reasoner=Reasoner(settings), registry=default_registry(), settings=settings)
    assert "- hermes_run(" in planner.system_prompt
    planner._runtime_up = False
    assert "- hermes_run(" not in planner.system_prompt and "- computer_" not in planner.system_prompt
    assert (
        "- document_read(" in planner.system_prompt and "{{previous.table_ops.csv}}" in planner.system_prompt
    )
    plan = planner._offline_plan("Compare my invoices with ledger.xlsx and save a file", ContextBundle())
    assert not plan.steps and plan.unanswered and not plan.needs_research


async def test_existing_writer_saves_shortlist_and_preserves_source(settings, workspace):
    from app.agents.sandbox import LocalSandbox

    ctx = ToolContext(settings=settings, sandbox=LocalSandbox(settings))
    registry = default_registry()
    source = workspace / "budget.csv"
    original = "currency,cap\nUSD,500"
    source.write_text(original, encoding="utf-8")
    params = _rank(_row("a", 400, 1), _row("b", 75, None), _row("c", 350, 2))
    params["reference"] = source.read_text(encoding="utf-8")
    table = registry.require("table_ops")
    calculated = await table.run(params, ctx)
    assert (await table.verify(params, calculated, ctx)).verified
    writer = registry.require("fs_write")
    destination = workspace / "shortlist.csv"
    request = {"path": str(destination), "content": calculated.output["csv"], "overwrite": False}
    written = await writer.run(request, ctx)
    assert (await writer.verify(request, written, ctx)).verified
    with destination.open(encoding="utf-8", newline="") as file:
        saved = list(csv.DictReader(file))
    assert [row["name"] for row in saved] == ["c", "a"]
    assert not (await writer.run({**request, "path": str(source)}, ctx)).ok
    assert source.read_text(encoding="utf-8") == original


def test_ties_and_numeric_descending_filter_are_stable():
    params = dict(
        operation="rank",
        columns=["value"],
        source="metrics.csv",
        maximum="10",
        descending=True,
        rows="id,value\nb,10\nc,2\na,10\nd,100",
    )
    result = calculate(params)
    assert [r["id"] for r in result["rows"]] == ["a", "b", "c"]
    assert result["excluded"][0]["id"] == "d"


def test_duplicate_reference_does_not_create_a_cartesian_join():
    params = dict(
        operation="reconcile",
        columns=["amount"],
        rows="id,amount\nx,100",
        source="a.csv",
        reference="id,amount\nx,100\nx,101",
        reference_source="b.csv",
    )
    result = calculate(params)
    assert not result["rows"]
    assert len(result["issues"]) == 3
    assert result["csv"] and all(row["status"] == "Duplicate reference key" for row in result["issues"])


async def test_broken_runtime_probe_hides_unavailable_gestures(settings):
    class Broken:
        async def probe(self):
            raise TimeoutError

    planner = Planner(
        reasoner=Reasoner(settings), registry=default_registry(), settings=settings, runtime=Broken()
    )
    await planner.plan("hello", ContextBundle())
    assert "hermes_run" not in planner.system_prompt and "computer_click" not in planner.system_prompt


async def test_draft_name_collision_never_overwrites(settings, monkeypatch):
    from uuid import UUID

    monkeypatch.setattr("app.tools.productivity.uuid4", lambda: UUID(int=1))
    tool = default_registry().require("message_send")
    ctx = ToolContext(settings=settings)
    first = {"body": "Original", "draft_only": True}
    saved = await tool.run(first, ctx)
    assert saved.ok
    assert not (await tool.run({**first, "body": "Replacement"}, ctx)).ok
    assert (await tool.verify(first, saved, ctx)).verified

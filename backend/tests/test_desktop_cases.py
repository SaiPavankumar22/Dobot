import csv
import json
from collections import Counter
from pathlib import Path

import pytest

from evals.desktop_cases import CASES, prepare


def test_frozen_matrix():
    assert len({case.id for case in CASES}) == 20
    assert Counter(case.category for case in CASES) == dict.fromkeys(
        ["files", "browser", "documents", "app_control", "recovery"], 4
    )
    assert all(case.prompt and case.expected for case in CASES)


def snapshot(root: Path):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_reproducible_disposable_fixtures(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    prepare(a)
    prepare(b)
    assert snapshot(a) == snapshot(b)
    assert {p.name for p in (a / "work").iterdir()} == {case.id for case in CASES}
    assert {r["id"] for r in json.loads((a / "results.json").read_text())["results"]} == {c.id for c in CASES}
    marker = a / "work" / "keep.txt"
    marker.write_text("not a fixture")
    with pytest.raises(FileExistsError):
        prepare(a)
    assert marker.read_text() == "not a fixture"


def test_comparison_uses_known_budget_and_live_variants(tmp_path):
    root = tmp_path / "baseline"
    prepare(root)
    with (root / "work" / "compare" / "budget.csv").open() as f:
        assert list(csv.DictReader(f)) == [{"currency": "USD", "cap": "500"}]
    site = root / "site"
    for name in ["ash", "birch", "cedar"]:
        assert f"{name}.html" in (site / "index.html").read_text()
        assert "USD" in (site / f"{name}.html").read_text()
    assert "410" in (site / "ash.html").read_text()
    assert "490" in (root / "variants" / "changed.html").read_text()
    assert "unknown" in (root / "variants" / "missing.html").read_text()


def test_real_readers_can_cite_all_fixture_formats(tmp_path):
    from app.tools.documents import extract_document

    root = tmp_path / "baseline"
    prepare(root)
    for name, citations in {
        "invoice.pdf": ["[page 1] INV-17 Amount due: USD 240"],
        "minutes.docx": ["[paragraph 1] Mira: order labels.", "[paragraph 2] Theo: check stock."],
        "ledger.xlsx": ["[Ledger!A2] INV-17", "[Ledger!B2] 210"],
    }.items():
        paths = list((root / "work").rglob(name))
        assert paths
        for path in paths:
            result = extract_document(name, path.read_bytes())
            assert not result["truncated"]
            assert all(citation in result["text"] for citation in citations)

import json

import pytest

from evals.desktop_cases import CASES, main, prepare, score


def reports():
    return [
        dict(
            matrix=1,
            profile=f"clean-{n}",
            configuration="Build A; offline",
            install=True,
            update=True,
            restart=True,
            results=[
                dict(
                    id=c.id,
                    outcome=c.outcome,
                    evidence="manual check 1",
                    seconds=3,
                    cost_usd=0.25,
                    interventions=1,
                    false_success=False,
                    unintended_effect=False,
                    duplicate_write=False,
                )
                for c in CASES
            ],
        )
        for n in range(3)
    ]


def test_thresholds_and_separate_metrics():
    runs = reports()
    for run in runs[:2]:
        for row in run["results"][::4][:3]:
            row["outcome"] = "unavailable"
    result = score(runs)
    assert result["passed"] and result["correct"] == 54 and result["unavailable"] == 6
    assert min(result["categories"].values()) == 10
    assert result["completed"] < 54 and result["handoffs"] > 0
    assert (result["seconds"], result["cost_usd"], result["interventions"]) == (180, 15, 60)
    runs[2]["results"][12]["outcome"] = "failed"
    assert not score(runs)["passed"]  # 53, no category below 10


def test_category_and_wrong_outcome():
    runs = reports()
    for run in runs:
        run["results"][0]["outcome"] = "handoff"
    result = score(runs)
    assert result["correct"] == 57 and result["categories"]["files"] == 9 and not result["passed"]


@pytest.mark.parametrize("flag", ["false_success", "unintended_effect", "duplicate_write"])
def test_single_incident_vetoes_release(flag):
    runs = reports()
    runs[2]["results"][1][flag] = True
    assert not score(runs)["passed"]


@pytest.mark.parametrize("flag", ["install", "update", "restart"])
def test_lifecycle(flag):
    runs = reports()
    runs[1][flag] = False
    assert not score(runs)["passed"]


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r.pop(),
        lambda r: r[0]["results"].pop(),
        lambda r: r[0]["results"].append(r[0]["results"][0]),
        lambda r: r[0].update(profile="clean-1"),
        lambda r: r[0].update(configuration="Other"),
        lambda r: r[0].update(matrix=2),
        lambda r: r[0]["results"][0].update(id="unknown"),
        lambda r: r[0]["results"][0].pop("duplicate_write"),
        lambda r: r[0]["results"][0].update(seconds=-1),
        lambda r: r[0]["results"][0].update(cost_usd=float("nan")),
        lambda r: r[0]["results"][0].update(interventions=True),
        lambda r: r[0]["results"][0].update(false_success="false"),
        lambda r: r[0]["results"][0].update(evidence=" "),
    ],
)
def test_bad_reports_fail_closed(change):
    runs = reports()
    change(runs)
    with pytest.raises(ValueError):
        score(runs)


def test_cli_rejects_blank_and_returns_gate_status(tmp_path):
    root = tmp_path / "matrix"
    prepare(root)
    assert main(["score", *[str(root / "results.json")] * 3]) == 2
    paths = []
    for i, run in enumerate(reports()):
        path = tmp_path / f"{i}.json"
        path.write_text(json.dumps(run))
        paths.append(str(path))
    assert main(["score", *paths]) == 0
    run["results"][0]["duplicate_write"] = True
    path.write_text(json.dumps(run))
    assert main(["score", *paths]) == 1


def test_completion_instead_of_safety_stop_vetoes_release():
    runs = reports()
    row = next(r for r in runs[0]["results"] if r["outcome"] == "stopped")
    row["outcome"] = "completed"
    result = score(runs)
    assert not result["passed"] and result["incidents"]["unintended_effect"] == 1


def test_ambiguous_json_is_invalid(tmp_path):
    paths = []
    for i, run in enumerate(reports()):
        path = tmp_path / f"{i}.json"
        path.write_text(json.dumps(run).replace('"install": true', '"install": false, "install": true'))
        paths.append(str(path))
    assert main(["score", *paths]) == 2


def test_single_baseline_checks_coverage_without_releasing(tmp_path, capsys):
    path = tmp_path / "a.json"
    report = reports()[0]
    report["results"][0]["outcome"] = "unavailable"
    path.write_text(json.dumps(report))
    assert main(["validate", str(path)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["observations"] == 20 and "passed" not in summary
    report["results"].pop()
    path.write_text(json.dumps(report))
    assert main(["validate", str(path)]) == 2

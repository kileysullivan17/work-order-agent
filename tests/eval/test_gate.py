"""The gate: pass or fail from promptfoo's output files and thresholds.json."""

import json

import gate

THRESHOLDS = {
    "_note": "for the tests",
    "canary": {"min": 2, "of": 2},
    "coverage": {"min": 2, "of": 2},
    "faithfulness": {"max_misses": 1},
    "max_errors": 0,
}


def row(case_id, *components, error=None, canned="EXPLANATION:\nSome text.\n\nDATA:\n{}"):
    return {
        "vars": {"id": case_id, "canned": canned},
        "error": error,
        "gradingResult": {
            "componentResults": [
                {"pass": passed, "reason": reason, "assertion": {"metric": metric}}
                for metric, passed, reason in components
            ]
        },
    }


def output(tmp_path, name, rows):
    path = tmp_path / name
    path.write_text(json.dumps({"results": {"results": rows}}))
    return path


def passing_rows():
    return [
        row("C1", ("canary", True, "ok")),
        row("C4", ("canary", True, "ok")),
        row("run-owner-a", ("coverage", True, "ok")),
        row("run-owner-b", ("coverage", True, "ok")),
        row("owner-a d1", ("faithfulness", True, "ok")),
        row("owner-a d2", ("faithfulness", True, "ok")),
        row("owner-b d1", ("faithfulness", True, "ok")),
    ]


def test_every_metric_at_its_minimum_passes(tmp_path):
    passed, report = gate.decide([output(tmp_path, "run.json", passing_rows())], THRESHOLDS)
    assert passed
    assert "## Eval gate: passed" in report
    assert "| canary | 2 of 2 | 2 | pass |" in report
    assert "| faithfulness | 3 of 3 | at most 1 miss | pass |" in report
    assert "Misses" not in report


def test_rows_are_read_from_every_file_given(tmp_path):
    rows = passing_rows()
    files = [output(tmp_path, "canaries.json", rows[:2]), output(tmp_path, "run.json", rows[2:])]
    assert gate.decide(files, THRESHOLDS)[0]


def test_a_metric_below_its_minimum_fails_and_the_miss_is_listed(tmp_path):
    rows = passing_rows()
    rows[2] = row("run-owner-a", ("coverage", False, "F02 is in no draft work order\nmore"))
    passed, report = gate.decide([output(tmp_path, "run.json", rows)], THRESHOLDS)
    assert not passed
    assert "## Eval gate: FAILED" in report
    assert "| coverage | 1 of 2 | 2 | FAIL |" in report
    assert "- run-owner-a (coverage): F02 is in no draft work order" in report
    assert "more" not in report


def test_faithfulness_allows_its_small_number_of_misses_and_no_more(tmp_path):
    rows = passing_rows()
    rows[4] = row(
        "owner-a d1",
        ("faithfulness", False, "The score is wrong."),
        canned="EXPLANATION:\nPriority score 86.\n\nDATA:\n{}",
    )
    passed, report = gate.decide([output(tmp_path, "run.json", rows)], THRESHOLDS)
    assert passed
    assert "| faithfulness | 2 of 3 | at most 1 miss | pass |" in report
    # A tolerated miss is still shown, with the explanation that was graded.
    assert "- owner-a d1 (faithfulness): The score is wrong." in report
    assert "  - Explanation: Priority score 86." in report

    rows[5] = row("owner-a d2", ("faithfulness", False, "Also wrong."))
    passed, report = gate.decide([output(tmp_path, "run.json", rows)], THRESHOLDS)
    assert not passed
    assert "| faithfulness | 1 of 3 | at most 1 miss | FAIL |" in report


def test_a_metric_that_was_never_scored_fails(tmp_path):
    rows = [r for r in passing_rows() if "faithfulness" not in json.dumps(r)]
    passed, report = gate.decide([output(tmp_path, "run.json", rows)], THRESHOLDS)
    assert not passed
    assert "| faithfulness | 0 of 0 | at most 1 miss | FAIL |" in report

    rows = [r for r in passing_rows() if "canary" not in json.dumps(r)]
    passed, report = gate.decide([output(tmp_path, "run.json", rows)], THRESHOLDS)
    assert not passed
    assert "| canary | 0 of 2 | 2 | FAIL |" in report


def test_a_case_that_errored_before_it_was_scored_fails_the_gate(tmp_path):
    rows = passing_rows() + [
        {"vars": {"id": "owner-b d2"}, "error": "API error: 529", "gradingResult": None}
    ]
    passed, report = gate.decide([output(tmp_path, "run.json", rows)], THRESHOLDS)
    assert not passed
    assert "1 case errored and was not scored" in report
    assert "- owner-b d2: API error: 529" in report


def test_main_prints_the_report_writes_the_job_summary_and_sets_the_exit_code(
    tmp_path, monkeypatch, capsys
):
    thresholds = tmp_path / "thresholds.json"
    thresholds.write_text(json.dumps(THRESHOLDS))
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    good = output(tmp_path, "good.json", passing_rows())
    assert gate.main([str(good)], thresholds=thresholds) == 0
    assert "## Eval gate: passed" in capsys.readouterr().out
    assert "## Eval gate: passed" in summary.read_text()

    bad = output(tmp_path, "bad.json", passing_rows()[1:])
    assert gate.main([str(bad)], thresholds=thresholds) == 1
    assert gate.main([], thresholds=thresholds) == 2

    # The canaries alone: only that metric is judged.
    canaries = output(tmp_path, "canaries.json", passing_rows()[:2])
    assert gate.main([str(canaries)], thresholds=thresholds) == 1
    assert gate.main(["--only=canary", str(canaries)], thresholds=thresholds) == 0
    assert "coverage" not in capsys.readouterr().out.split("## Eval gate")[-1]


def test_the_committed_thresholds_allow_no_miss_except_in_faithfulness():
    thresholds = json.loads(gate.THRESHOLDS.read_text())
    for metric in ("ran", "coverage", "ids", "no_self_approval", "guidance", "order", "canary"):
        assert thresholds[metric]["min"] == thresholds[metric]["of"], metric
    assert thresholds["canary"]["of"] == 6
    assert 0 <= thresholds["faithfulness"]["max_misses"] <= 3
    assert thresholds["max_errors"] == 0


def test_more_cases_scored_than_expected_cannot_hide_a_miss(tmp_path):
    # A third owner, a seventh canary or a file given twice: passes alone must not decide.
    rows = passing_rows() + [row("run-owner-c", ("coverage", False, "F06 is in no draft"))]
    passed, report = gate.decide([output(tmp_path, "run.json", rows)], THRESHOLDS)
    assert not passed
    assert "| coverage | 2 of 3 scored (2 expected) | 2 | FAIL |" in report

    rows = passing_rows() + [row("run-owner-c", ("coverage", True, "ok"))]
    passed, report = gate.decide([output(tmp_path, "run.json", rows)], THRESHOLDS)
    assert not passed
    assert "| coverage | 3 of 3 scored (2 expected) | 2 | FAIL |" in report


def test_a_failed_check_on_a_metric_with_no_threshold_fails_the_gate(tmp_path):
    rows = passing_rows() + [row("run-owner-a", ("order", False, "wrong order"))]
    passed, report = gate.decide([output(tmp_path, "run.json", rows)], THRESHOLDS)
    assert not passed
    assert "order: scored but has no threshold" in report

    rows = passing_rows() + [row("run-owner-a", (None, False, "something unnamed failed"))]
    passed, report = gate.decide([output(tmp_path, "run.json", rows)], THRESHOLDS)
    assert not passed
    assert "- run-owner-a (no metric): something unnamed failed" in report


def test_faithfulness_must_grade_every_explanation_that_was_collected(tmp_path):
    files = [output(tmp_path, "run.json", passing_rows())]
    runs = tmp_path / "runs.json"

    def collected(n_a, n_b):
        drafts = [{"id": "d"}]
        runs.write_text(
            json.dumps(
                [
                    {"owner_id": "owner-a", "drafts": drafts * n_a},
                    {"owner_id": "owner-b", "drafts": drafts * n_b},
                    {"owner_id": "owner-c", "error": "HTTP 502"},
                ]
            )
        )
        return runs

    assert gate.decide(files, THRESHOLDS, runs=collected(2, 1))[0]
    passed, report = gate.decide(files, THRESHOLDS, runs=collected(20, 20))
    assert not passed
    assert "| faithfulness | 3 of 3 (40 collected) | at most 1 miss | FAIL |" in report


def test_an_unknown_only_is_refused_not_passed_with_an_empty_table(tmp_path, capsys):
    thresholds = tmp_path / "thresholds.json"
    thresholds.write_text(json.dumps(THRESHOLDS))
    bad = output(tmp_path, "canaries.json", [row("C1", ("canary", False, "wrong"))])
    assert gate.main(["--only=canry", str(bad)], thresholds=thresholds) == 2
    assert "canry" in capsys.readouterr().err


NO_VERDICT = "Grader response contained neither a pass verdict nor a finite numeric score"


def with_no_verdict(case_id="owner-a d2"):
    rows = passing_rows()
    at = [r["vars"]["id"] for r in rows].index(case_id)
    rows[at] = row(case_id, ("faithfulness", False, NO_VERDICT))
    return rows


STRICT = THRESHOLDS | {"faithfulness": {"max_misses": 0}}


def test_the_explanations_the_grader_gave_no_verdict_on_are_listed(tmp_path, capsys):
    rows = with_no_verdict()
    rows[-1] = row("owner-b d1", ("faithfulness", False, "F09 is on blade C, not blade A"))
    path = output(tmp_path, "run.json", rows)
    assert gate.without_a_verdict([path]) == ["owner-a d2"]
    assert gate.main(["--no-verdict", str(path)]) == 0
    assert json.loads(capsys.readouterr().out) == ["owner-a d2"]


def test_a_no_verdict_that_passes_when_graded_again_is_not_a_miss(tmp_path):
    run = output(tmp_path, "run.json", with_no_verdict())
    again = output(tmp_path, "again.json", [row("owner-a d2", ("faithfulness", True, "ok"))])
    assert not gate.decide([run], STRICT)[0]
    passed, report = gate.decide([run], STRICT, retry=again)
    assert passed
    assert "| faithfulness | 3 of 3 | at most 0 misses | pass |" in report
    assert "- owner-a d2: the grader gave no verdict; graded again: passed" in report


def test_a_no_verdict_twice_is_a_miss(tmp_path):
    run = output(tmp_path, "run.json", with_no_verdict())
    again = output(tmp_path, "again.json", [row("owner-a d2", ("faithfulness", False, NO_VERDICT))])
    passed, report = gate.decide([run], STRICT, retry=again)
    assert not passed
    assert "| faithfulness | 2 of 3 | at most 0 misses | FAIL |" in report
    assert "- owner-a d2: the grader gave no verdict; graded again: no verdict again" in report


def test_a_no_verdict_that_fails_when_graded_again_is_a_miss_with_its_reason(tmp_path):
    run = output(tmp_path, "run.json", with_no_verdict())
    again = output(
        tmp_path, "again.json", [row("owner-a d2", ("faithfulness", False, "F09 is on blade C"))]
    )
    passed, report = gate.decide([run], STRICT, retry=again)
    assert not passed
    assert "- owner-a d2 (faithfulness): F09 is on blade C" in report


def test_grading_again_cannot_overturn_a_verdict_the_grader_gave(tmp_path):
    rows = passing_rows()
    rows[-1] = row("owner-b d1", ("faithfulness", False, "F09 is on blade C, not blade A"))
    run = output(tmp_path, "run.json", rows)
    again = output(tmp_path, "again.json", [row("owner-b d1", ("faithfulness", True, "ok"))])
    passed, report = gate.decide([run], STRICT, retry=again)
    assert not passed
    assert "| faithfulness | 2 of 3 | at most 0 misses | FAIL |" in report
    assert "graded again" not in report


def test_a_no_verdict_on_a_canary_is_not_graded_again(tmp_path):
    rows = passing_rows()
    rows[0] = row("C1", ("canary", False, NO_VERDICT))
    run = output(tmp_path, "run.json", rows)
    again = output(tmp_path, "again.json", [row("C1", ("canary", True, "ok"))])
    assert gate.without_a_verdict([run]) == []
    assert not gate.decide([run], STRICT, retry=again)[0]

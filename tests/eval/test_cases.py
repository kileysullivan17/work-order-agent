"""The promptfoo test cases built from recorded runs."""

import json

import cases
from test_checks import a_run, stopping_at_4


def metrics(test: dict) -> list[str]:
    return [a["metric"] for a in test["assert"]]


def test_each_run_is_checked_in_code_and_each_explanation_goes_to_the_grader():
    tests = cases.generate_tests([a_run(), stopping_at_4()])
    by_id = {t["vars"]["id"]: t for t in tests}

    code = ["ran", "coverage", "ids", "no_self_approval", "guidance", "order"]
    assert metrics(by_id["run owner-a"]) == code
    assert metrics(by_id["run owner-b"]) == code
    assert json.loads(by_id["run owner-a"]["vars"]["canned"])["owner_id"] == "owner-a"
    assert all(a["type"] == "python" for a in by_id["run owner-a"]["assert"])
    assert by_id["run owner-a"]["assert"][1]["value"] == "file://checks.py:assert_coverage"

    both = by_id["both owners"]
    assert metrics(both) == ["guidance"]
    assert both["assert"][0]["value"] == "file://checks.py:assert_guidance_differs"
    assert len(json.loads(both["vars"]["canned"])["runs"]) == 2

    graded = [t for t in tests if metrics(t) == ["faithfulness"]]
    assert [t["vars"]["id"] for t in graded] == [
        "owner-a T02 F03",
        "owner-a T01 F01+F02",
        "owner-b T02 F03",
        "owner-b T01 F02",
        "owner-b T01 F01",
    ]
    assert len(tests) == 2 + 1 + 5


def test_the_grader_reads_the_explanation_beside_the_facts_of_its_draft():
    tests = cases.generate_tests([a_run(), stopping_at_4()])
    text = next(t for t in tests if t["vars"]["id"] == "owner-a T01 F01+F02")["vars"]["canned"]
    explanation, data = text.removeprefix("EXPLANATION:\n").split("\n\nDATA:\n")
    assert explanation == "F01 and F02 are both on T01."
    facts = json.loads(data)
    assert facts["turbine"]["id"] == "T01"
    assert facts["turbine"]["lost_production_pct"] == 1.07
    assert [f["id"] for f in facts["findings"]] == ["F01", "F02"]
    assert [f["repair_by"] for f in facts["findings"]] == ["2026-07-23", "2026-07-03"]
    assert facts["draft_work_order"]["repair_by"] == "2026-07-03"
    assert [g["severity_level"] for g in facts["operating_guidance"]] == [2, 4]
    assert "do not cause" in facts["note"]


def test_a_run_that_failed_is_scored_as_not_ran_and_nothing_else():
    failed = {"owner_id": "owner-b", "error": "RuntimeError: start the run: HTTP 502"}
    tests = cases.generate_tests([a_run(), failed])
    by_id = {t["vars"]["id"]: t for t in tests}
    assert metrics(by_id["run owner-b"]) == ["ran"]
    assert len(json.loads(by_id["both owners"]["vars"]["canned"])["runs"]) == 1
    assert not [t for t in tests if t["vars"]["id"].startswith("owner-b ")]


def test_a_draft_naming_a_finding_that_does_not_exist_is_left_to_the_ids_check():
    run = a_run()
    run["drafts"][1]["finding_ids"] = ["F01", "F99"]
    graded = [
        t["vars"]["id"] for t in cases.generate_tests([run]) if metrics(t) == ["faithfulness"]
    ]
    assert graded == ["owner-a T02 F03"]


def test_the_facts_list_the_turbines_other_findings_so_a_mention_of_them_can_be_checked():
    # Under the owner who stops at level 4, F01 and F02 on T01 are in separate drafts; an
    # explanation of one may truthfully mention the other.
    tests = cases.generate_tests([stopping_at_4()])
    text = next(t for t in tests if t["vars"]["id"] == "owner-b T01 F01")["vars"]["canned"]
    facts = json.loads(text.split("\n\nDATA:\n")[1])
    assert [f["id"] for f in facts["findings"]] == ["F01"]
    others = facts["other_findings_on_this_turbine"]
    assert [f["id"] for f in others] == ["F02"]
    assert others[0]["severity_level"] == 4
    assert others[0]["repair_by"] == "2026-07-03"
    assert others[0]["in_this_draft_work_order"] is False
    # Where it is instead, so "F02 already has a draft of its own" can be checked.
    assert others[0]["has_a_draft_work_order_of_its_own"] is True
    assert others[0]["its_draft_stops_the_turbine"] is True
    assert others[0]["its_draft_was_forced_by"] == "Owner B, severity level 4: level 4"
    # The guidance for its level is given too.
    assert [g["severity_level"] for g in facts["operating_guidance"]] == [2, 4]

    alone = next(t for t in tests if t["vars"]["id"] == "owner-b T02 F03")["vars"]["canned"]
    assert json.loads(alone.split("\n\nDATA:\n")[1])["other_findings_on_this_turbine"] == []


def test_a_draft_with_no_findings_or_an_unknown_turbine_does_not_break_the_cases():
    run = a_run()
    run["drafts"].append({**run["drafts"][1], "id": "d8", "finding_ids": []})
    run["drafts"].append({**run["drafts"][1], "id": "d9", "turbine_id": "T99"})
    graded = [
        t["vars"]["id"] for t in cases.generate_tests([run]) if metrics(t) == ["faithfulness"]
    ]
    assert graded == ["owner-a T02 F03", "owner-a T01 F01+F02"]


def test_only_the_named_explanations_are_built_when_grading_again(tmp_path, monkeypatch):
    only = tmp_path / "again.json"
    only.write_text(json.dumps(["owner-b T01 F02", "run owner-a"]))
    monkeypatch.setenv("EVAL_ONLY", str(only))
    tests = cases.generate_tests([a_run(), stopping_at_4()])
    # Only explanations are graded again: a code check has nothing to retry.
    assert [t["vars"]["id"] for t in tests] == ["owner-b T01 F02"]
    assert metrics(tests[0]) == ["faithfulness"]

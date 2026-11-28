"""The canaries rest on real figures: a faithful one must match the data in data/."""

import json

import canaries
from facts import repository_run


def facts_of(case_id: str) -> dict:
    case = next(c for c in canaries.CASES if c["id"] == case_id)
    return canaries.facts_for(case["draft"], repository_run(canaries.OWNER))


def test_three_canaries_are_faithful_and_three_are_broken_in_one_way_each():
    assert [c["good"] for c in canaries.CASES] == [True, True, True, False, False, False]
    faithful = {c["explanation"] for c in canaries.CASES if c["good"]}
    for case in canaries.CASES:
        if not case["good"]:
            assert case["explanation"] not in faithful, f"{case['id']} changed nothing"


def test_the_faithful_canaries_cite_the_figures_the_data_holds():
    t11 = facts_of("C1")
    by_id = {f["id"]: f for f in t11["findings"]}
    assert t11["turbine"]["lost_production_pct"] == 3.02
    assert (by_id["F11"]["severity_level"], by_id["F11"]["priority_score"]) == (4, 75.0)
    assert by_id["F11"]["repair_by"] == "2021-11-26"
    assert [by_id[i]["priority_score"] for i in ("F12", "F14")] == [45.0, 45.0]
    assert [by_id[i]["repair_by"] for i in ("F12", "F14")] == ["2022-09-27", "2022-09-27"]
    assert (by_id["F13"]["severity_level"], by_id["F13"]["repair_by"]) == (1, None)
    assert t11["draft_work_order"] == {
        "priority_score": 75.0,
        "repair_by": "2021-11-26",
        "stops_the_turbine": False,
        "forced_by": None,
    }

    t12 = facts_of("C2")
    assert t12["turbine"]["lost_production_pct"] == 0.5
    assert t12["findings"][0] | {"location": "", "description": ""} == {
        "id": "F28",
        "location": "",
        "description": "",
        "found_on": "2021-09-27",
        "severity_level": 4,
        "severity_points": 55,
        "priority_score": 68.0,
        "repair_by": "2021-11-26",
    }

    t05 = facts_of("C3")
    assert t05["findings"][0]["severity_level"] == 5
    assert t05["findings"][0]["priority_score"] == 80.0
    assert t05["findings"][0]["repair_by"] == "2021-10-11"
    assert t05["operating_guidance"][0]["stops_the_turbine"] is True
    assert t05["owner"] == "North Owner (invented)"


def test_each_canary_becomes_one_test_that_only_the_right_verdict_passes():
    tests = canaries.generate_tests()
    assert [t["vars"]["id"] for t in tests] == ["C1", "C2", "C3", "C4", "C5", "C6"]
    kinds = [t["assert"][0]["type"] for t in tests]
    assert kinds == ["llm-rubric"] * 3 + ["not-llm-rubric"] * 3
    assert {t["assert"][0]["metric"] for t in tests} == {"canary"}
    for t in tests:
        text = t["vars"]["canned"]
        assert text.startswith("EXPLANATION:\n") and "\n\nDATA:\n" in text
        json.loads(text.split("\n\nDATA:\n")[1])

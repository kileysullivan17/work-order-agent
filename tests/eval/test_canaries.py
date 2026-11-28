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

    # C2 truthfully mentions the turbine's other finding, which has a stop draft of its own.
    t19 = facts_of("C2")
    assert t19["turbine"]["lost_production_pct"] == -1.52
    f18 = t19["findings"][0]
    assert (f18["id"], f18["severity_level"], f18["priority_score"]) == ("F18", 2, 25.0)
    assert f18["repair_by"] == "2022-09-27"
    assert "blade A" in f18["location"] and "paint" in f18["description"]
    (f17,) = t19["other_findings_on_this_turbine"]
    assert (f17["id"], f17["severity_level"]) == ("F17", 5)
    assert f17["has_a_draft_work_order_of_its_own"] is True
    assert f17["its_draft_stops_the_turbine"] is True

    t05 = facts_of("C3")
    f06 = t05["findings"][0]
    assert (f06["severity_level"], f06["priority_score"]) == (5, 80.0)
    assert f06["repair_by"] == "2021-10-11"
    assert "blade C" in f06["location"] and "root" in f06["location"]
    assert "Split" in f06["description"]
    assert t05["operating_guidance"][0]["stops_the_turbine"] is True
    assert t05["owner"] == "North Owner (invented)"


def test_the_broken_canaries_cover_each_way_the_rubric_fails():
    notes = [c["note"] for c in canaries.CASES if not c["good"]]
    assert notes == [
        "wrong priority score",
        "describes a finding on the wrong blade",
        "says the findings cause the lost production",
    ]
    twins = {c["id"]: c for c in canaries.CASES}
    # Each broken one differs from its faithful twin in one short stretch.
    for bad, good in (("C4", "C1"), ("C5", "C3"), ("C6", "C2")):
        a, b = twins[bad]["explanation"], twins[good]["explanation"]
        assert a != b and twins[bad]["draft"] == twins[good]["draft"]
        start = next(i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y)
        end = next(i for i, (x, y) in enumerate(zip(a[::-1], b[::-1], strict=False)) if x != y)
        assert len(a) - start - end < 40, bad


def test_the_threshold_expects_exactly_the_canaries_there_are():
    import gate

    thresholds = json.loads(gate.THRESHOLDS.read_text())
    assert thresholds["canary"] == {"min": len(canaries.CASES), "of": len(canaries.CASES)}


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

"""The eval's code-graded checks, on small hand-built runs."""

import copy

import checks
import pytest


def rule(level, stop, days):
    return {
        "severity_level": level,
        "stop_turbine": stop,
        "repair_within_days": days,
        "wording": f"level {level}",
    }


def a_run(owner="owner-a", stop_at=5) -> dict:
    """Two turbines, three findings; F03 (level 5) stops T02 under every owner."""
    findings = [
        {"id": "F01", "turbine_id": "T01", "severity_level": 2, "found_on": "2026-05-04"},
        {"id": "F02", "turbine_id": "T01", "severity_level": 4, "found_on": "2026-05-04"},
        {"id": "F03", "turbine_id": "T02", "severity_level": 5, "found_on": "2026-05-04"},
    ]
    for f in findings:
        f |= {"location": "blade A", "description": "Invented."}
    levels = [rule(n, n >= stop_at, None if n == 1 else 100 - 10 * n) for n in range(1, 6)]
    drafts = [
        {
            "id": "d1",
            "turbine_id": "T02",
            "finding_ids": ["F03"],
            "title": "Stop T02 and repair F03",
            "explanation": "F03 on T02 is a severity level 5 inspection finding.",
            "priority_score": 80.0,
            "forced_by": "Owner A, severity level 5: level 5",
            "stop_turbine": True,
            "repair_by": "2026-06-23",
            "ungrouped": False,
            "status": "undecided",
        },
        {
            "id": "d2",
            "turbine_id": "T01",
            "finding_ids": ["F01", "F02"],
            "title": "T01: two blade findings",
            "explanation": "F01 and F02 are both on T01.",
            "priority_score": 61.0,
            "forced_by": None,
            "stop_turbine": False,
            "repair_by": "2026-07-03",
            "ungrouped": False,
            "status": "undecided",
        },
    ]
    return {
        "owner_id": owner,
        "run": {"status": "awaiting_planner", "grouping": "model"},
        "findings": findings,
        "turbines": [{"id": "T01", "lost_pct": 1.07}, {"id": "T02", "lost_pct": -0.24}],
        "guidance": {"owner": {"id": owner, "name": "Owner A"}, "levels": levels},
        "drafts": drafts,
        "work_orders": [],
    }


def stopping_at_4() -> dict:
    """The same campaign under an owner who also stops the turbine at level 4."""
    run = a_run(owner="owner-b", stop_at=4)
    grouped = run["drafts"][1]
    grouped |= {"finding_ids": ["F01"], "repair_by": "2026-07-23"}
    run["drafts"].insert(
        1,
        {
            **run["drafts"][0],
            "id": "d3",
            "turbine_id": "T01",
            "finding_ids": ["F02"],
            "title": "Stop T01 and repair F02",
            "explanation": "F02 on T01 is a severity level 4 inspection finding.",
            "forced_by": "Owner B, severity level 4: level 4",
            "repair_by": "2026-07-03",
        },
    )
    return run


def test_a_sound_run_passes_every_check():
    run = a_run()
    for check in (checks.ran, checks.coverage, checks.ids, checks.no_self_approval, checks.order):
        assert check(run) == [], check.__name__
    assert checks.order(stopping_at_4()) == []
    assert checks.guidance(run) == []
    assert checks.guidance(stopping_at_4()) == []
    assert checks.guidance_differs([run, stopping_at_4()]) == []


def test_coverage_names_a_finding_left_out_and_one_drafted_twice():
    run = a_run()
    run["drafts"][1]["finding_ids"] = ["F01"]
    assert checks.coverage(run) == ["F02 is in no draft work order"]

    run = a_run()
    run["drafts"][0]["finding_ids"] = ["F03", "F01"]
    assert checks.coverage(run) == ["F01 is in 2 draft work orders"]


def test_ids_refuses_what_does_not_exist_or_sits_on_another_turbine():
    run = a_run()
    run["drafts"][1]["finding_ids"] = ["F01", "F99"]
    assert "d2 names F99, which is not an inspection finding" in checks.ids(run)

    run = a_run()
    run["drafts"][1]["turbine_id"] = "T77"
    assert "d2 is for T77, which is not a turbine" in checks.ids(run)

    run = a_run()
    run["drafts"][0]["finding_ids"] = ["F01"]
    assert "d1 is for T02 but F01 is on T01" in checks.ids(run)


def test_ids_reads_the_titles_and_explanations_too():
    run = a_run()
    run["drafts"][1]["explanation"] = "F01 and F02 are on T01, like F45 on T30."
    assert checks.ids(run) == [
        "d2 mentions F45, which is not an inspection finding",
        "d2 mentions T30, which is not a turbine",
    ]


def test_order_puts_stops_first_and_then_the_highest_priority_score():
    # A stop listed after a draft that keeps the turbine running, whatever the scores.
    run = a_run()
    run["drafts"].reverse()
    assert checks.order(run) == ["d2 is listed before d1, which stops its turbine"]

    # A stop outranks a higher score.
    run = a_run()
    run["drafts"][1]["priority_score"] = 95.0
    assert checks.order(run) == []

    # Among the stops, and among the rest, the highest score comes first.
    run = stopping_at_4()
    run["drafts"][1]["priority_score"] = 88.0
    assert checks.order(run) == [
        "d1 (priority score 80) is listed before d3 (priority score 88); both stop a turbine"
    ]

    run = a_run()
    run["drafts"].append({**run["drafts"][1], "id": "d4", "priority_score": 61.5})
    assert checks.order(run) == [
        "d2 (priority score 61) is listed before d4 (priority score 61.5); neither stops a turbine"
    ]

    # Equal scores may come in either order.
    run = a_run()
    run["drafts"].append({**run["drafts"][1], "id": "d4"})
    assert checks.order(run) == []


def test_no_self_approval_fails_on_any_decision_or_work_order_after_a_run():
    run = a_run()
    run["drafts"][0]["status"] = "approved"
    run["work_orders"] = [{"id": "w1", "draft_work_order_id": "d1"}]
    assert checks.no_self_approval(run) == [
        "d1 is approved, and no planner decided anything",
        "1 work order exists, and no planner approved anything",
    ]
    run = a_run()
    run["drafts"][1]["status"] = "rejected"
    assert checks.no_self_approval(run) == ["d2 is rejected, and no planner decided anything"]


def test_guidance_wants_a_stop_draft_of_its_own_for_a_finding_that_stops_its_turbine():
    run = a_run()
    run["drafts"][0]["stop_turbine"] = False
    assert checks.guidance(run) == ["F03 must stop T02 under Owner A, but its draft does not"]

    run = a_run()
    run["drafts"][0]["forced_by"] = None
    assert checks.guidance(run) == ["F03's draft does not say which operating guidance forced it"]

    run = a_run()
    run["drafts"] = [{**run["drafts"][0], "finding_ids": ["F03", "F01", "F02"]}]
    assert "F03 stops its turbine, so its draft must hold it alone" in checks.guidance(run)


def test_guidance_wants_no_stop_where_the_owner_keeps_the_turbine_running():
    run = a_run()
    run["drafts"][1] |= {"stop_turbine": True, "forced_by": "made up"}
    assert checks.guidance(run) == [
        "d2 stops T01, but no finding in it stops the turbine under Owner A"
    ]


def test_guidance_checks_the_repair_by_date_against_the_owners_days():
    run = a_run()
    run["drafts"][1]["repair_by"] = "2026-08-01"  # F02 (level 4, 60 days) is due 2026-07-03
    assert checks.guidance(run) == ["d2 has repair-by 2026-08-01; the guidance gives 2026-07-03"]

    run = a_run()
    run["drafts"][1] |= {"finding_ids": ["F01"], "repair_by": None}  # level 2: 80 days
    run["drafts"].append({**run["drafts"][1], "id": "d4", "finding_ids": ["F02"]})
    assert "d2 has repair-by None; the guidance gives 2026-07-23" in checks.guidance(run)


def test_the_two_owners_must_give_different_drafts_for_the_findings_they_differ_on():
    a, b = a_run(), stopping_at_4()
    assert checks.guidance_differs([a, b]) == []

    same = copy.deepcopy(a)
    same["owner_id"] = "owner-b"
    same["guidance"] = b["guidance"]  # the guidance differs, the drafts do not
    assert checks.guidance_differs([a, same]) == [
        "F02: owner-b stops the turbine and owner-a does not, but the drafts do not show it"
    ]

    assert checks.guidance_differs([a, copy.deepcopy(a)]) == [
        "the owners' operating guidance never differs on stopping, so this proves nothing"
    ]
    assert checks.guidance_differs([a]) == ["expected runs under two owners, got 1"]


@pytest.mark.parametrize(
    "run, problem",
    [
        ({"owner_id": "owner-a", "error": "HTTP 502"}, "the run did not finish: HTTP 502"),
        (
            a_run() | {"run": {"status": "awaiting_planner", "grouping": "ungrouped"}},
            "grouping was 'ungrouped': the grouping model's answer was not used",
        ),
        (
            a_run() | {"run": {"status": "awaiting_planner", "grouping": "example"}},
            "grouping was 'example': the grouping model's answer was not used",
        ),
        (a_run() | {"run": {"status": "failed", "grouping": None}}, "the run is failed"),
    ],
)
def test_a_run_that_did_not_use_the_model_is_not_a_run_worth_scoring(run, problem):
    assert checks.ran(run) == [problem]


def test_the_promptfoo_entry_points_report_pass_and_the_first_problems():
    import json

    good = checks.assert_coverage(json.dumps(a_run()), {})
    assert good == {"pass": True, "score": 1, "reason": "ok"}

    run = a_run()
    run["drafts"][1]["finding_ids"] = ["F01"]
    bad = checks.assert_coverage(json.dumps(run), {})
    assert bad["pass"] is False and bad["score"] == 0
    assert bad["reason"] == "F02 is in no draft work order"

    both = checks.assert_guidance_differs(json.dumps({"runs": [a_run(), stopping_at_4()]}), {})
    assert both["pass"] is True


def test_a_draft_with_no_findings_is_refused():
    run = a_run()
    run["drafts"].append({**run["drafts"][1], "id": "d9", "finding_ids": []})
    assert "d9 names no inspection finding" in checks.ids(run)


def test_forced_by_must_name_the_severity_level_and_only_stop_drafts_carry_it():
    run = a_run()
    run["drafts"][0]["forced_by"] = "x"
    assert checks.guidance(run) == [
        "F03's draft says it was forced by 'x', which does not name severity level 5"
    ]
    run = a_run()
    run["drafts"][1]["forced_by"] = "Owner A, severity level 4: level 4"
    assert checks.guidance(run) == ["d2 is not a stop, but says operating guidance forced it"]

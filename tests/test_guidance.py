"""Operating guidance applied as hard rules, in code, before any model runs."""

import json
from datetime import date
from pathlib import Path

import pytest

from work_order_agent.guidance import ForcedDraft, GuidanceOutcome, apply_guidance
from work_order_agent.seed import read_campaign, read_owners

REPO = Path(__file__).parent.parent
DATA = REPO / "data"
FOUND_ON = date(2021, 9, 27)


def guidance(owner_id: str) -> dict:
    """An owner's guidance in the shape GET /api/operating-guidance returns."""
    owner = next(o for o in read_owners(DATA) if o["id"] == owner_id)
    return {"owner": {"id": owner["id"], "name": owner["name"]}, "levels": owner["guidance"]}


NORTH = guidance("owner-north")
SOUTH = guidance("owner-south")


def finding(finding_id: str, level: int, turbine_id: str = "T01", found_on="2021-09-27") -> dict:
    return {
        "id": finding_id,
        "turbine_id": turbine_id,
        "location": "blade A, tip",
        "severity_level": level,
        "description": "Invented test finding.",
        "found_on": found_on,
    }


def test_the_same_finding_gives_a_different_outcome_under_each_owner():
    serious = [finding("F01", 4)]
    north, south = apply_guidance(serious, NORTH), apply_guidance(serious, SOUTH)
    assert north != south

    # North keeps a level 4 running and lets it be grouped; repair within 60 days.
    assert north == GuidanceOutcome(
        forced=[], repair_by={"F01": date(2021, 11, 26)}, groupable=["F01"]
    )
    # South stops the turbine for a level 4: a draft of its own, repair within 30 days.
    assert south.groupable == []
    assert south.repair_by == {"F01": date(2021, 10, 27)}
    assert south.forced == [
        ForcedDraft(
            finding_id="F01",
            turbine_id="T01",
            severity_level=4,
            stop_turbine=True,
            repair_by=date(2021, 10, 27),
            forced_by=(
                "South Owner (invented), severity level 4: Stop the turbine. Repair within 30 days."
            ),
        )
    ]


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_the_two_owners_differ_at_every_severity_level(level):
    one = [finding("F01", level)]
    assert apply_guidance(one, NORTH) != apply_guidance(one, SOUTH)


def test_a_forced_finding_is_never_groupable_and_every_finding_is_one_or_the_other():
    findings = [finding(f"F{n:02d}", level) for n, level in enumerate([5, 1, 4, 3, 5, 2], 1)]
    for owner in (NORTH, SOUTH):
        outcome = apply_guidance(findings, owner)
        forced = [f.finding_id for f in outcome.forced]
        assert set(forced).isdisjoint(outcome.groupable)
        assert sorted(forced + outcome.groupable) == [f["id"] for f in findings]
    assert [f.finding_id for f in apply_guidance(findings, NORTH).forced] == ["F01", "F05"]
    assert [f.finding_id for f in apply_guidance(findings, SOUTH).forced] == ["F01", "F03", "F05"]
    assert apply_guidance(findings, SOUTH).groupable == ["F02", "F04", "F06"]


def test_two_forced_findings_on_one_turbine_get_a_draft_each():
    outcome = apply_guidance([finding("F01", 5, "T03"), finding("F02", 5, "T03")], NORTH)
    assert [(f.finding_id, f.turbine_id) for f in outcome.forced] == [
        ("F01", "T03"),
        ("F02", "T03"),
    ]


def test_a_level_with_no_repair_window_gets_no_repair_by_date():
    # North sets no date for level 1.
    outcome = apply_guidance([finding("F01", 1), finding("F02", 2)], NORTH)
    assert outcome.repair_by == {"F02": date(2022, 9, 27)}
    assert outcome.groupable == ["F01", "F02"]
    # South dates every level.
    assert apply_guidance([finding("F01", 1)], SOUTH).repair_by == {"F01": date(2022, 9, 27)}


def test_a_forced_draft_with_no_repair_window_carries_no_date():
    stop_undated = {
        "owner": {"id": "owner-x", "name": "Owner X"},
        "levels": [
            {
                "severity_level": n,
                "stop_turbine": n == 5,
                "repair_within_days": None,
                "wording": "W.",
            }
            for n in range(1, 6)
        ],
    }
    outcome = apply_guidance([finding("F01", 5)], stop_undated)
    assert outcome.repair_by == {}
    assert outcome.forced[0].repair_by is None
    assert outcome.forced[0].forced_by == "Owner X, severity level 5: W."


def test_repair_by_counts_from_the_day_the_finding_was_found():
    early = finding("F01", 3, found_on="2021-01-31")
    late = finding("F02", 3, found_on=date(2024, 2, 29))
    outcome = apply_guidance([early, late], SOUTH)  # 90 days
    assert outcome.repair_by == {"F01": date(2021, 5, 1), "F02": date(2024, 5, 29)}


def test_the_whole_campaign_under_each_owner():
    campaign = read_campaign(DATA)
    level = {f["id"]: f["severity_level"] for f in campaign}
    north, south = apply_guidance(campaign, NORTH), apply_guidance(campaign, SOUTH)
    assert [f.finding_id for f in north.forced] == ["F06", "F17"]
    assert [f.finding_id for f in south.forced] == [
        "F04", "F06", "F11", "F17", "F19", "F20", "F28",
    ]  # fmt: skip
    assert len(north.groupable) == 28 and len(south.groupable) == 23
    # North leaves its level 1 findings undated; South dates all thirty.
    assert set(level) - set(north.repair_by) == {i for i, n in level.items() if n == 1}
    assert len(south.repair_by) == 30
    assert all(f.stop_turbine for f in north.forced + south.forced)


def test_it_accepts_what_the_maintenance_api_returns(tmp_path):
    # JSON round trip: dates arrive as text, exactly as the agent's client hands them over.
    findings = json.loads(json.dumps([finding("F01", 5)]))
    outcome = apply_guidance(findings, json.loads(json.dumps(NORTH)))
    assert outcome.forced[0].repair_by == date(2021, 10, 11)


def test_guidance_that_leaves_out_a_level_is_refused_when_a_finding_needs_it():
    partial = {"owner": NORTH["owner"], "levels": NORTH["levels"][:3]}
    assert apply_guidance([finding("F01", 2)], partial).groupable == ["F01"]
    with pytest.raises(ValueError, match="no operating guidance for severity level 4"):
        apply_guidance([finding("F01", 4)], partial)


def test_guidance_that_gives_one_level_twice_is_refused():
    doubled = {"owner": NORTH["owner"], "levels": NORTH["levels"] + NORTH["levels"][:1]}
    with pytest.raises(ValueError, match="severity level 1 twice"):
        apply_guidance([finding("F01", 2)], doubled)


def test_the_same_finding_given_twice_is_refused():
    with pytest.raises(ValueError, match="F01"):
        apply_guidance([finding("F01", 2), finding("F01", 3)], NORTH)


def test_no_findings_gives_an_empty_outcome():
    assert apply_guidance([], NORTH) == GuidanceOutcome(forced=[], repair_by={}, groupable=[])


def test_the_outcome_does_not_depend_on_any_score():
    # Guidance runs after scoring, but reads only the finding and the operating guidance.
    scored = [finding("F01", 5) | {"priority_score": 12.0}]
    assert apply_guidance(scored, NORTH) == apply_guidance([finding("F01", 5)], NORTH)

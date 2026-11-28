"""The priority score: calculated from severity level and lost production, never judged."""

import csv
import json
import math
import re
from pathlib import Path

import pytest

from work_order_agent.scoring import (
    PRODUCTION_POINTS,
    SEVERITY_POINTS,
    priority_score,
    production_standing,
    score_findings,
)

REPO = Path(__file__).parent.parent
DATA = REPO / "data"
DOC = REPO / "docs" / "priority-score.md"


def turbines() -> list[dict]:
    with (DATA / "turbines.csv").open(newline="") as f:
        return [
            {"id": r["turbine_id"], "lost_pct": float(r["lost_pct"])} for r in csv.DictReader(f)
        ]


def lost_pct(turbine_id: str) -> float:
    return next(t["lost_pct"] for t in turbines() if t["id"] == turbine_id)


def farm() -> list[float]:
    return [t["lost_pct"] for t in turbines()]


def findings() -> list[dict]:
    return json.loads((DATA / "campaign.json").read_text())["findings"]


# The worked examples of docs/priority-score.md, with the same figures.
WORKED_EXAMPLES = [
    # finding, turbine, severity level, standing, priority score
    ("F17", "T19", 5, 0.0, 80.0),  # severe, on a turbine that beat its baseline
    ("F13", "T11", 1, 1.0, 30.0),  # mild, on the turbine with the most lost production
    ("F07", "T08", 3, 0.95, 59.0),  # moderate on a turbine losing output ...
    ("F20", "T16", 4, 0.0, 55.0),  # ... comes before serious on one losing none
    ("F11", "T11", 4, 1.0, 75.0),  # the most a level 4 can score ...
    ("F06", "T05", 5, 0.0, 80.0),  # ... is less than the least a level 5 can
    ("F28", "T12", 4, 0.65, 68.0),
    ("F29", "T13", 1, 0.35, 17.0),  # 0.01 percent lost still counts as a place in the order
]


@pytest.mark.parametrize(
    ("finding_id", "turbine_id", "level", "standing", "score"), WORKED_EXAMPLES
)
def test_the_worked_examples_have_exactly_these_values(
    finding_id, turbine_id, level, standing, score
):
    finding = next(f for f in findings() if f["id"] == finding_id)
    assert (finding["turbine_id"], finding["severity_level"]) == (turbine_id, level)
    assert production_standing(lost_pct(turbine_id), farm()) == standing
    assert priority_score(level, lost_pct(turbine_id), farm()) == score


def test_a_severe_finding_on_a_healthy_turbine_comes_before_a_mild_one_on_the_worst():
    severe_healthy = priority_score(5, lost_pct("T19"), farm())
    mild_worst = priority_score(1, lost_pct("T11"), farm())
    assert severe_healthy > mild_worst


def test_a_turbine_that_beat_its_baseline_scores_as_zero_lost_production():
    # Review Focus 4.
    for level in range(1, 6):
        at_zero = priority_score(level, 0.0, farm())
        assert priority_score(level, -1.52, farm()) == at_zero == SEVERITY_POINTS[level]
        assert priority_score(level, -250.0, farm()) == at_zero
    assert production_standing(-1.52, farm()) == 0.0


def test_the_score_never_falls_as_lost_production_rises():
    steps = [-2.0, -0.5, 0.0, 0.005, 0.01, 0.2, 0.5, 0.95, 0.96, 1.5, 3.02, 9.0]
    for level in range(1, 6):
        scores = [priority_score(level, pct, farm()) for pct in steps]
        assert scores == sorted(scores)
        assert scores[0] < scores[-1]


def test_the_score_rises_with_every_severity_level():
    for pct in (-1.0, 0.0, 0.3, 1.0, 3.02):
        scores = [priority_score(level, pct, farm()) for level in range(1, 6)]
        assert all(a < b for a, b in zip(scores, scores[1:], strict=False))


def test_lost_production_can_lift_a_finding_past_one_severity_level_but_not_two():
    step = SEVERITY_POINTS[2] - SEVERITY_POINTS[1]
    assert step < PRODUCTION_POINTS < 2 * step
    assert priority_score(3, 3.02, farm()) > priority_score(4, 0.0, farm())
    assert priority_score(2, 3.02, farm()) < priority_score(4, 0.0, farm())


def test_nothing_below_level_five_comes_before_a_level_five():
    assert priority_score(4, 99.0, farm()) < priority_score(5, -99.0, farm())


def test_the_score_stays_between_zero_and_one_hundred():
    assert priority_score(1, -5.0, farm()) == 10.0
    assert priority_score(5, 50.0, farm()) == 100.0


def test_standing_is_the_share_of_the_other_turbines_with_less_lost_production():
    assert production_standing(2.0, [0.0, 1.0, 2.0, 3.0, -4.0]) == 0.75
    assert production_standing(3.0, [0.0, 1.0, 2.0, 3.0, -4.0]) == 1.0
    # Two turbines with the same figure stand level.
    assert production_standing(0.95, farm()) == 0.75
    # A farm of one turbine has nothing to compare with.
    assert production_standing(2.0, [2.0]) == 0.0
    # A figure above everything in the farm still tops out at 1.
    assert production_standing(9.0, [0.0, 1.0]) == 1.0


@pytest.mark.parametrize("level", [0, 6, -1, 2.5, "3", None, True])
def test_a_severity_level_outside_one_to_five_is_refused(level):
    with pytest.raises(ValueError, match="severity level"):
        priority_score(level, 0.5, farm())


@pytest.mark.parametrize("pct", [math.nan, math.inf, -math.inf])
def test_a_lost_production_figure_that_is_not_a_number_is_refused(pct):
    with pytest.raises(ValueError, match="lost production"):
        priority_score(3, pct, farm())
    with pytest.raises(ValueError, match="lost production"):
        priority_score(3, 0.5, [0.1, pct])


def test_an_empty_farm_is_refused():
    with pytest.raises(ValueError, match="farm"):
        priority_score(3, 0.5, [])


def test_score_findings_puts_the_campaign_in_priority_order():
    scored = score_findings(findings(), turbines())
    assert len(scored) == 30
    assert {s.finding_id for s in scored} == {f["id"] for f in findings()}
    scores = [s.priority_score for s in scored]
    assert scores == sorted(scores, reverse=True)
    # Level 5 first, then the level 4 on the turbine with the most lost production.
    assert [s.finding_id for s in scored[:3]] == ["F06", "F17", "F11"]
    assert scored[0].priority_score == scored[1].priority_score == 80.0
    assert scored[-1].finding_id == "F21"  # level 1 on a turbine that lost nothing
    first = scored[0]
    assert (first.turbine_id, first.severity_level, first.lost_pct, first.standing) == (
        "T05",
        5,
        -0.01,
        0.0,
    )


def test_equal_scores_are_ordered_by_severity_level_then_finding_id():
    farm_of_three = [{"id": "T01", "lost_pct": 0.0}, {"id": "T02", "lost_pct": 1.0}]
    farm_of_three.append({"id": "T03", "lost_pct": 2.0})

    def finding(finding_id, turbine_id, level):
        return {"id": finding_id, "turbine_id": turbine_id, "severity_level": level}

    scored = score_findings(
        [finding("F03", "T01", 2), finding("F02", "T01", 2), finding("F01", "T03", 1)],
        farm_of_three,
    )
    # F01 scores 10 + 20 = 30; the two level 2 findings score 25.
    assert [s.finding_id for s in scored] == ["F01", "F02", "F03"]
    assert [s.priority_score for s in scored] == [30.0, 25.0, 25.0]


def test_the_order_does_not_depend_on_the_order_findings_arrive_in():
    forwards = score_findings(findings(), turbines())
    backwards = score_findings(list(reversed(findings())), list(reversed(turbines())))
    assert forwards == backwards


def test_a_finding_on_a_turbine_missing_from_the_table_is_refused():
    with pytest.raises(ValueError, match="T99"):
        score_findings([{"id": "F01", "turbine_id": "T99", "severity_level": 3}], turbines())


def doc_rows(heading: str) -> list[list[str]]:
    """The body rows of the table under a heading of docs/priority-score.md."""
    section = DOC.read_text().split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in row.strip("|").split("|")] for row in rows[2:]]


def test_the_doc_lists_the_whole_campaign_in_the_order_the_code_gives():
    scored = score_findings(findings(), turbines())
    expected = [
        [
            str(place),
            s.finding_id,
            s.turbine_id,
            str(s.severity_level),
            f"{s.lost_pct:.2f}",
            f"{s.standing:.2f}",
            f"{s.priority_score:.1f}",
        ]
        for place, s in enumerate(scored, start=1)
    ]
    assert doc_rows("The whole campaign in priority order") == expected


def test_the_doc_shows_the_worked_examples_with_the_tested_values():
    rows = doc_rows("Worked examples")
    shown = [(r[0], r[1], int(r[2]), float(r[4]), float(r[6])) for r in rows]
    assert shown == WORKED_EXAMPLES


def test_the_doc_states_the_points_the_code_uses():
    text = DOC.read_text()
    for level, points in SEVERITY_POINTS.items():
        assert re.search(rf"\| {level} \| {points} \|", text), level
    assert f"{PRODUCTION_POINTS} × standing" in text
    assert "invented" in text and "do not cause the measured lost production" in text
    assert "Hill of Towie wind farm open dataset" in text


def raw_percentage_order(scored):
    """The alternative of docs/priority-score.md: points for the percentage itself, to 3%."""

    def score(s):
        return round(SEVERITY_POINTS[s.severity_level] + 20 * min(max(s.lost_pct, 0), 3) / 3, 1)

    return sorted(scored, key=lambda s: (-score(s), -s.severity_level, s.finding_id))


def overrides(order) -> tuple[int, list[str]]:
    """Pairs where the finding with the lower severity level comes first, and the turbines
    those findings are on, the one with the most lost production first."""
    pairs = [
        (first, later)
        for place, first in enumerate(order)
        for later in order[place + 1 :]
        if first.severity_level < later.severity_level
    ]
    lifting = {first.turbine_id: first.lost_pct for first, _ in pairs}
    return len(pairs), sorted(lifting, key=lambda t: -lifting[t])


def test_the_doc_compares_the_two_formulas_with_the_figures_the_code_gives():
    scored = score_findings(findings(), turbines())
    expected = []
    for name, order in (
        ("Standing (proposed)", scored),
        ("Raw percentage", raw_percentage_order(scored)),
    ):
        pairs, lifting = overrides(order)
        expected.append([name, str(pairs), ", ".join(lifting)])
    assert doc_rows("The alternative") == expected
    assert expected[0][1:] == ["28", "T11, T08, T01, T14"]
    assert expected[1][1:] == ["11", "T11"]


def test_one_place_is_worth_the_same_whatever_the_size_of_the_step():
    # The first limit in the doc: 0.97 to 1.07 percent counts as much as 2.09 to 3.02.
    def step(low, high):
        return round(production_standing(high, farm()) - production_standing(low, farm()), 2)

    assert step(0.97, 1.07) == step(2.09, 3.02) == 0.05
    text = DOC.read_text()
    assert "from 0.97% to 1.07%" in text and "from 2.09% to 3.02%" in text

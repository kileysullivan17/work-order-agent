"""The invented inspection campaign, the draft severity wording and the two owners' guidance."""

import csv
import json
import os
import re
import subprocess
from collections import Counter
from datetime import date
from pathlib import Path

from work_order_agent.seed import read_campaign, read_owners

REPO = Path(__file__).parent.parent
DATA = REPO / "data"
PLACEMENT = REPO / "docs" / "campaign-placement.md"
SCAN = REPO / "scripts" / "scan.sh"


def turbines() -> dict[str, float]:
    with (DATA / "turbines.csv").open(newline="") as f:
        return {row["turbine_id"]: float(row["lost_pct"]) for row in csv.DictReader(f)}


def thirds() -> tuple[set[str], set[str]]:
    """The seven turbines with the least lost production, and the seven with the most."""
    ordered = sorted(turbines(), key=lambda t: (turbines()[t], t))
    return set(ordered[:7]), set(ordered[-7:])


def campaign() -> dict:
    return json.loads((DATA / "campaign.json").read_text())


def findings() -> list[dict]:
    return campaign()["findings"]


def owners() -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((DATA / "guidance").glob("*.json"))]


def severity_levels() -> dict:
    return json.loads((DATA / "severity_levels.json").read_text())


def avoided_terms() -> list[str]:
    terms = []
    for line in (REPO / "CONTEXT.md").read_text().splitlines():
        if line.startswith("_Avoid_:"):
            for term in line.removeprefix("_Avoid_:").split(","):
                terms.append(re.sub(r"\(.*?\)", "", term).strip())
    return terms


# The campaign


def test_the_campaign_has_about_thirty_findings_with_unique_ids():
    ids = [f["id"] for f in findings()]
    assert 28 <= len(ids) <= 32
    assert len(set(ids)) == len(ids)
    assert all(re.fullmatch(r"F\d\d", i) for i in ids)


def test_every_finding_is_on_a_turbine_in_the_lost_production_table():
    assert {f["turbine_id"] for f in findings()} <= set(turbines())


def test_every_finding_has_a_severity_level_from_1_to_5_and_all_five_are_used():
    levels = [f["severity_level"] for f in findings()]
    assert all(type(n) is int and 1 <= n <= 5 for n in levels)
    assert set(levels) == {1, 2, 3, 4, 5}


def test_every_finding_has_exactly_the_planned_fields_filled_in():
    for f in findings():
        assert set(f) == {"id", "turbine_id", "location", "severity_level", "description"}, f
        assert f["location"].strip() and f["description"].strip(), f


def test_the_campaign_has_one_date_after_the_assessed_period():
    inspected_on = date.fromisoformat(campaign()["inspected_on"])
    assert inspected_on > date(2021, 9, 22)
    assert {f["found_on"] for f in read_campaign(DATA)} == {inspected_on}


def test_at_least_four_severe_findings_sit_on_turbines_performing_as_expected():
    lowest, _ = thirds()
    severe = [f for f in findings() if f["severity_level"] >= 4 and f["turbine_id"] in lowest]
    assert len(severe) >= 4


def test_at_least_four_mild_findings_sit_on_turbines_with_the_most_lost_production():
    _, highest = thirds()
    mild = [f for f in findings() if f["severity_level"] <= 2 and f["turbine_id"] in highest]
    assert len(mild) >= 4


def test_some_severe_findings_sit_on_turbines_with_the_most_lost_production_too():
    _, highest = thirds()
    assert any(f["severity_level"] >= 4 and f["turbine_id"] in highest for f in findings())


def test_some_turbines_have_several_findings_so_there_is_something_to_group():
    per_turbine = Counter(f["turbine_id"] for f in findings())
    assert sum(1 for n in per_turbine.values() if n >= 2) >= 4


def test_the_campaign_says_it_is_invented():
    note = campaign()["note"].lower()
    assert "invented" in note and "do not cause" in note


def test_the_seed_reads_the_campaign_in_the_shape_the_database_takes():
    rows = read_campaign(DATA)
    assert len(rows) == len(findings())
    assert set(rows[0]) == {
        "id",
        "turbine_id",
        "location",
        "severity_level",
        "description",
        "found_on",
    }


# The severity wording


def test_the_severity_wording_covers_the_five_levels_and_is_marked_draft_or_approved():
    wording = severity_levels()
    assert wording["status"] in {"draft", "approved"}
    assert [level["severity_level"] for level in wording["levels"]] == [1, 2, 3, 4, 5]
    for level in wording["levels"]:
        assert level["name"].strip() and level["wording"].strip()


# The two owners


def test_there_are_two_invented_owners_each_with_guidance_for_all_five_levels():
    assert len(owners()) == 2
    assert len({o["id"] for o in owners()}) == 2
    for owner in owners():
        assert "invented" in owner["name"].lower()
        assert [g["severity_level"] for g in owner["guidance"]] == [1, 2, 3, 4, 5]
        for g in owner["guidance"]:
            assert set(g) == {"severity_level", "stop_turbine", "repair_within_days", "wording"}
            assert g["wording"].strip()


def test_the_owners_differ_on_which_level_forces_a_stop():
    def first_stop(owner):
        return min(g["severity_level"] for g in owner["guidance"] if g["stop_turbine"])

    a, b = owners()
    assert first_stop(a) != first_stop(b)
    for owner in (a, b):
        stops = [g["stop_turbine"] for g in owner["guidance"]]
        assert stops[-1] is True
        assert stops == sorted(stops)  # once a level stops the turbine, every higher one does


def test_the_owners_differ_on_the_repair_by_window_at_every_level():
    a, b = owners()
    for ga, gb in zip(a["guidance"], b["guidance"], strict=True):
        assert ga["repair_within_days"] != gb["repair_within_days"], ga["severity_level"]


def test_a_more_severe_level_never_gets_a_longer_repair_by_window():
    for owner in owners():
        windows = [g["repair_within_days"] for g in owner["guidance"]]
        days = [float("inf") if w is None else w for w in windows]
        assert days == sorted(days, reverse=True)
        assert all(w is None or (type(w) is int and w > 0) for w in windows)


def test_the_guidance_wording_states_the_same_window_and_stop_as_the_numbers():
    for owner in owners():
        for g in owner["guidance"]:
            wording = g["wording"].lower()
            assert ("stop the turbine" in wording) == g["stop_turbine"], g
            if g["repair_within_days"] is not None:
                assert f"{g['repair_within_days']} days" in wording, g


def test_the_seed_reads_the_owners_in_the_shape_the_database_takes():
    assert [o["id"] for o in read_owners(DATA)] == sorted(o["id"] for o in owners())


# Wording


def test_the_data_files_use_none_of_the_avoided_terms():
    text = " ".join(
        p.read_text().lower()
        for p in [DATA / "campaign.json", DATA / "severity_levels.json", PLACEMENT]
        + sorted((DATA / "guidance").glob("*.json"))
    )
    used = [t for t in avoided_terms() if re.search(rf"\b{re.escape(t.lower())}\b", text)]
    assert used == []


# The placement table


def test_the_placement_table_lists_every_finding_with_its_turbine_and_level():
    rows = {}
    for line in PLACEMENT.read_text().splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) >= 4 and re.fullmatch(r"F\d\d", cells[0]):
            rows[cells[0]] = (cells[1], int(cells[2]), float(cells[3]))
    lost = turbines()
    assert rows == {
        f["id"]: (f["turbine_id"], f["severity_level"], lost[f["turbine_id"]]) for f in findings()
    }


def test_the_placement_page_says_the_findings_are_invented_and_cause_nothing():
    text = " ".join(PLACEMENT.read_text().split())
    assert "invented" in text
    assert "do not cause the measured lost production" in text


# The scan script


def test_the_scan_script_is_runnable_and_names_no_home_directory():
    assert os.access(SCAN, os.X_OK)
    assert subprocess.run(["bash", "-n", str(SCAN)]).returncode == 0
    assert "/Users/" not in SCAN.read_text()

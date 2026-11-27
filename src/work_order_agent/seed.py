"""Loads the shared reference data into the database.

    uv run python -m work_order_agent.seed

Reads DATABASE_URL from the environment or .env. Safe to run again: turbines and owners are
replaced by ID and the campaign is replaced whole. Workspaces are not touched.
"""

import csv
import json
from datetime import date
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .db import make_sessions
from .models import CampaignFinding, Guidance, Owner, Turbine
from .settings import get_settings

DATA = Path(__file__).parent.parent.parent / "data"


def seed_turbines(session: Session, path: Path) -> int:
    """The lost production table, one turbine for each row of data/turbines.csv."""
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        session.merge(
            Turbine(
                id=row["turbine_id"],
                baseline_from=date.fromisoformat(row["baseline_from"]),
                baseline_to=date.fromisoformat(row["baseline_to"]),
                assessed_from=date.fromisoformat(row["assessed_from"]),
                assessed_to=date.fromisoformat(row["assessed_to"]),
                records_assessed=int(row["records_assessed"]),
                expected_mwh=float(row["expected_mwh"]),
                actual_mwh=float(row["actual_mwh"]),
                lost_mwh=float(row["lost_mwh"]),
                lost_pct=float(row["lost_pct"]),
                farm_curve_lost_pct=float(row["farm_curve_lost_pct"]),
            )
        )
    return len(rows)


def seed_owner(session: Session, owner: dict) -> None:
    """An owner and its operating guidance: one entry for each severity level."""
    session.merge(Owner(id=owner["id"], name=owner["name"]))
    session.flush()
    session.execute(delete(Guidance).where(Guidance.owner_id == owner["id"]))
    for level in owner["guidance"]:
        session.add(Guidance(owner_id=owner["id"], **level))


def seed_campaign(session: Session, findings: list[dict]) -> None:
    """The inspection campaign that each new workspace copies, replacing the one before.

    Workspaces that already exist keep the copy they were given.
    """
    session.execute(delete(CampaignFinding))
    session.add_all(CampaignFinding(**finding) for finding in findings)


def stale_owners(session: Session, owners: list[dict]) -> list[str]:
    """Owners in the database that the files no longer hold.

    They are left alone, because workspaces and draft work orders may refer to them.
    """
    kept = {owner["id"] for owner in owners}
    return sorted(set(session.scalars(select(Owner.id))) - kept)


def read_owners(data: Path) -> list[dict]:
    """The owners and their operating guidance, one file for each owner in data/guidance/."""
    return [json.loads(path.read_text()) for path in sorted((data / "guidance").glob("*.json"))]


def read_campaign(data: Path) -> list[dict]:
    """The findings of data/campaign.json, each dated with the campaign's one date."""
    campaign = json.loads((data / "campaign.json").read_text())
    found_on = date.fromisoformat(campaign["inspected_on"])
    return [finding | {"found_on": found_on} for finding in campaign["findings"]]


def main() -> None:
    url = get_settings().database_url
    if not url:
        raise SystemExit("DATABASE_URL is not set; put it in .env")
    with make_sessions(url)() as session, session.begin():
        turbines = seed_turbines(session, DATA / "turbines.csv")
        owners = read_owners(DATA)
        for owner in owners:
            seed_owner(session, owner)
        findings = read_campaign(DATA)
        seed_campaign(session, findings)
        stale = stale_owners(session, owners)
    print(
        f"Seeded {turbines} turbines, {len(owners)} owners with their operating guidance, "
        f"and {len(findings)} inspection findings."
    )
    if stale:
        print(
            f"Left in place, but no longer in data/guidance/: {', '.join(stale)}. "
            "Remove them by hand if no workspace uses them."
        )


if __name__ == "__main__":
    main()

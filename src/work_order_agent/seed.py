"""Loads the shared reference data into the database.

    uv run python -m work_order_agent.seed

Reads DATABASE_URL from the environment or .env. Safe to run again: rows are replaced by
ID. Workspaces are not touched.
"""

import csv
from datetime import date
from pathlib import Path

from sqlalchemy import delete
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
    """The inspection campaign that each new workspace copies."""
    for finding in findings:
        session.merge(CampaignFinding(**finding))


def main() -> None:
    url = get_settings().database_url
    if not url:
        raise SystemExit("DATABASE_URL is not set; put it in .env")
    with make_sessions(url)() as session, session.begin():
        n = seed_turbines(session, DATA / "turbines.csv")
    print(f"Seeded {n} turbines. Owners, operating guidance and the campaign arrive in Task 4.")


if __name__ == "__main__":
    main()

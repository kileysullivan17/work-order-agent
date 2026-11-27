"""Operating guidance applied as hard rules.

An owner's guidance says, for each severity level, whether the turbine must stop and how
soon the repair must happen. These rules run in code, after scoring and before any model:
a finding whose level requires a stop becomes a draft work order of its own and is never
grouped with others.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class ForcedDraft:
    """A draft work order the guidance requires, for one finding that stops its turbine."""

    finding_id: str
    turbine_id: str
    severity_level: int
    stop_turbine: bool
    repair_by: date | None
    forced_by: str  # the rule, in words the maintenance planner reads


@dataclass(frozen=True)
class GuidanceOutcome:
    forced: list[ForcedDraft]
    repair_by: dict[str, date]  # finding ID to date; a finding with no deadline is absent
    groupable: list[str]  # finding IDs the grouping step may put together


def _levels(guidance: Mapping) -> dict[int, Mapping]:
    levels: dict[int, Mapping] = {}
    for rule in guidance["levels"]:
        level = rule["severity_level"]
        if level in levels:
            raise ValueError(f"the operating guidance gives severity level {level} twice")
        levels[level] = rule
    return levels


def _day(value: date | str) -> date:
    return value if isinstance(value, date) else date.fromisoformat(value)


def apply_guidance(findings: Iterable[Mapping], guidance: Mapping) -> GuidanceOutcome:
    """Apply one owner's operating guidance to inspection findings.

    `findings` and `guidance` are as the maintenance API returns them: guidance has the
    owner and one rule for each severity level. Findings keep the order they came in.
    """
    levels = _levels(guidance)
    owner = guidance["owner"]["name"]
    forced: list[ForcedDraft] = []
    repair_by: dict[str, date] = {}
    groupable: list[str] = []
    seen: set[str] = set()
    for finding in findings:
        finding_id, level = finding["id"], finding["severity_level"]
        if finding_id in seen:
            raise ValueError(f"finding {finding_id} was given twice")
        seen.add(finding_id)
        if level not in levels:
            raise ValueError(f"{owner} has no operating guidance for severity level {level}")
        rule = levels[level]
        days = rule["repair_within_days"]
        due = None if days is None else _day(finding["found_on"]) + timedelta(days=days)
        if due is not None:
            repair_by[finding_id] = due
        if rule["stop_turbine"]:
            forced.append(
                ForcedDraft(
                    finding_id=finding_id,
                    turbine_id=finding["turbine_id"],
                    severity_level=level,
                    stop_turbine=True,
                    repair_by=due,
                    forced_by=f"{owner}, severity level {level}: {rule['wording']}",
                )
            )
        else:
            groupable.append(finding_id)
    return GuidanceOutcome(forced=forced, repair_by=repair_by, groupable=groupable)

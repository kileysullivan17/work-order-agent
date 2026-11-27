"""The priority score: a number calculated from an inspection finding's severity level and
its turbine's lost production, used to order findings. See docs/priority-score.md.

Pure functions. No model sets or changes a score; the order always comes from here.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

# Points for the severity level alone. Each step from 1 to 4 is 15 points; level 5 (the
# turbine should stop) starts above the most a level 4 can reach.
SEVERITY_POINTS = {1: 10, 2: 25, 3: 40, 4: 55, 5: 80}

# Points for lost production: this many for the turbine losing the most in the farm, none
# for a turbine losing nothing. More than one severity step, less than two.
PRODUCTION_POINTS = 20


def _floored(lost_pct: float) -> float:
    """Lost production with a turbine that beat its baseline counted as losing nothing."""
    if isinstance(lost_pct, bool) or not isinstance(lost_pct, int | float):
        raise ValueError(f"lost production must be a number, not {lost_pct!r}")
    if not math.isfinite(lost_pct):
        raise ValueError(f"lost production must be a finite number, not {lost_pct!r}")
    return max(float(lost_pct), 0.0)


def production_standing(lost_pct: float, farm_lost_pct: Sequence[float]) -> float:
    """Where a turbine stands in its farm for lost production, from 0 to 1.

    The share of the farm's other turbines that lost less than this one. `farm_lost_pct`
    is the lost production of every turbine in the farm, this one included. Negative
    figures count as zero, so every turbine that lost nothing stands at 0.
    """
    own = _floored(lost_pct)
    farm = [_floored(pct) for pct in farm_lost_pct]
    if not farm:
        raise ValueError("the farm has no turbines to compare with")
    if len(farm) == 1:
        return 0.0
    below = sum(1 for pct in farm if pct < own)
    return min(below / (len(farm) - 1), 1.0)


def priority_score(severity_level: int, lost_pct: float, farm_lost_pct: Sequence[float]) -> float:
    """The priority score of one inspection finding, from 10 to 100, to one decimal place."""
    if type(severity_level) is not int or severity_level not in SEVERITY_POINTS:
        raise ValueError(
            f"severity level must be a whole number from 1 to 5, not {severity_level!r}"
        )
    standing = production_standing(lost_pct, farm_lost_pct)
    return round(SEVERITY_POINTS[severity_level] + PRODUCTION_POINTS * standing, 1)


@dataclass(frozen=True)
class ScoredFinding:
    finding_id: str
    turbine_id: str
    severity_level: int
    lost_pct: float
    standing: float
    priority_score: float


def score_findings(findings: Iterable[Mapping], turbines: Iterable[Mapping]) -> list[ScoredFinding]:
    """Score every finding and return them in priority order.

    `findings` and `turbines` are as the maintenance API returns them. Highest score
    first; equal scores by severity level, highest first, then by finding ID.
    """
    lost = {turbine["id"]: turbine["lost_pct"] for turbine in turbines}
    farm = list(lost.values())
    scored = []
    for finding in findings:
        turbine_id = finding["turbine_id"]
        if turbine_id not in lost:
            raise ValueError(
                f"finding {finding['id']} is on {turbine_id}, which has no lost-production figure"
            )
        level = finding["severity_level"]
        scored.append(
            ScoredFinding(
                finding_id=finding["id"],
                turbine_id=turbine_id,
                severity_level=level,
                lost_pct=lost[turbine_id],
                standing=production_standing(lost[turbine_id], farm),
                priority_score=priority_score(level, lost[turbine_id], farm),
            )
        )
    return sorted(scored, key=lambda s: (-s.priority_score, -s.severity_level, s.finding_id))

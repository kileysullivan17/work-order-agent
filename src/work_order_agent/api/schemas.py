"""Request and response shapes of the maintenance API."""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..permissions import Action

Role = Literal["viewer", "planner", "admin"]
ActingRole = Literal["viewer", "planner", "admin", "agent"]
SeverityLevel = Annotated[int, Field(ge=1, le=5, description="1 (cosmetic) to 5 (stop).")]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TurbineOut(Out):
    id: str = Field(description="Dataset ID, T01 to T21.")
    baseline_from: date
    baseline_to: date
    assessed_from: date
    assessed_to: date
    records_assessed: int = Field(description="Normal-operation ten-minute records assessed.")
    expected_mwh: float
    actual_mwh: float
    lost_mwh: float = Field(description="Lost production: expected minus actual output.")
    lost_pct: float = Field(description="Lost production as a percentage of expected output.")
    farm_curve_lost_pct: float = Field(description="Cross-check only; not used in any score.")


class FindingOut(Out):
    id: str
    turbine_id: str
    location: str = Field(description="Where on the turbine the inspection finding is.")
    severity_level: SeverityLevel
    description: str
    found_on: date


class DraftWorkOrderIn(BaseModel):
    turbine_id: str
    finding_ids: list[str] = Field(
        min_length=1, description="Inspection findings to repair, all on this turbine."
    )
    title: str = Field(min_length=1, max_length=200)
    explanation: str = Field(
        min_length=1, description="Why these findings belong together and where they stand."
    )
    priority_score: float = Field(description="Calculated in code; decides the order.")
    forced_by: str | None = Field(
        default=None, description="The operating guidance that forced this draft, if any."
    )
    stop_turbine: bool = False
    repair_by: date | None = None
    ungrouped: bool = Field(
        default=False, description="True when grouping failed and each finding stands alone."
    )


class DraftWorkOrderOut(Out):
    id: uuid.UUID
    owner_id: str = Field(description="The owner whose operating guidance was applied.")
    turbine_id: str
    finding_ids: list[str]
    title: str
    explanation: str
    priority_score: float
    forced_by: str | None
    stop_turbine: bool
    repair_by: date | None
    ungrouped: bool
    status: Literal["undecided", "approved", "rejected"]
    created_at: datetime


class Edits(BaseModel):
    """What the maintenance planner changed while approving.

    Leave out what stays; a field sent as null also stays as the draft had it.
    """

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, min_length=1)
    repair_by: date | None = None


class WorkOrderOut(Out):
    id: uuid.UUID
    draft_work_order_id: uuid.UUID
    owner_id: str = Field(description="The owner whose operating guidance was applied.")
    turbine_id: str
    finding_ids: list[str]
    title: str
    description: str
    stop_turbine: bool
    repair_by: date | None
    created_at: datetime


class OwnerOut(Out):
    id: str
    name: str


class GuidanceLevelOut(Out):
    severity_level: SeverityLevel
    stop_turbine: bool = Field(description="Whether this level requires the turbine to stop.")
    repair_within_days: int | None = Field(description="How soon the repair must happen.")
    wording: str


class GuidanceOut(BaseModel):
    owner: OwnerOut
    levels: list[GuidanceLevelOut]


class WorkspaceOut(BaseModel):
    owner_id: str | None = Field(description="The owner whose operating guidance applies.")
    owners: list[OwnerOut]
    person: str | None = Field(description="Who is signed in. Empty for a guest.")
    role: ActingRole = Field(
        description="The signed-in person's role, or the one a guest is trying."
    )
    allowed: list[Action] = Field(description="What that role may do, besides reading.")


class OwnerChoice(BaseModel):
    owner_id: str


class RoleChoice(BaseModel):
    role: Role


class ActivityOut(Out):
    person: str | None = Field(description="Who did or tried it. Empty for a guest.")
    role: ActingRole = Field(description="The role in which it was done or tried.")
    action: Action
    outcome: Literal["done", "refused"]
    detail: str | None = Field(description="What it was done to, if anything.")
    at: datetime


class RunOut(Out):
    id: uuid.UUID
    owner_id: str = Field(description="The owner whose operating guidance the run applied.")
    status: Literal["running", "awaiting_planner", "complete", "failed"] = Field(
        description="awaiting_planner: draft work orders are saved and at least one is "
        "undecided. complete: the maintenance planner has decided every one."
    )
    grouping: Literal["model", "example", "ungrouped", "none"] | None = Field(
        description="How the inspection findings were grouped. model: by the grouping model. "
        "example: the day's limit on new runs was reached, so the groups of a stored example "
        "run were used. ungrouped: grouping failed and each finding stands alone. "
        "none: the operating guidance left nothing to group."
    )
    started_at: datetime

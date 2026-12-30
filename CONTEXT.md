# Inspection-to-work-order agent

## Language

**Maintenance planner**:
The person the agent works for: decides which repairs happen, in what order, and books them.
_Avoid_: user, operator, customer success engineer

**Inspection finding**:
One defect recorded during an inspection of an asset, with its location and severity.
_Avoid_: anomaly, issue, damage report

**Work order**:
A request to repair one or more inspection findings, created in the maintenance system for a planner to approve and schedule.
_Avoid_: ticket, job, task

**Turbine**:
One wind turbine in the open Hill of Towie dataset, identified by its dataset ID, with its own production history.
_Avoid_: asset (when a turbine is meant), WTG, unit

**Draft work order**:
A work order the agent has proposed but the maintenance planner has not approved. Nothing is booked until approval.
_Avoid_: pending order, suggestion

**Approval**:
The maintenance planner's decision to turn a draft work order into a work order, with or without edits. Only a person approves.
_Avoid_: sign-off, confirmation

**Priority score**:
A number calculated from an inspection finding's severity and its turbine's lost production, used to order findings. Calculated, never judged by the model.
_Avoid_: urgency, rank, risk score

**Lost production**:
The gap between a turbine's actual output and its expected output at the same wind speed, over a stated period. Downtime is not counted.
_Avoid_: downtime loss, availability loss, energy loss

**Inspection campaign**:
One round of inspections across the wind farm, producing a set of inspection findings dated together.
_Avoid_: survey, batch, job

**Severity level**:
A five-level ordinal rating of an inspection finding, from 1 (cosmetic) to 5 (the turbine should stop). The five-level shape is industry standard; the wording of each level is Kiley's own.
_Avoid_: category, grade, damage class

**Operating guidance**:
A turbine owner's rule for what each severity level requires, such as how soon a repair must happen or when the turbine must stop. Owners differ on this even when they share the five levels.
_Avoid_: policy, SLA, rules

**Role**:
What a person may do in a workspace: viewer, planner or admin. The API enforces it on every request.
_Avoid_: permission level, access tier

**Viewer**:
The role that reads everything and changes nothing.
_Avoid_: read-only account

**Admin**:
The role that reads the activity log and resets the workspace. An admin never decides a draft work order.
_Avoid_: superuser, administrator

**Guest**:
A visitor who has not signed in and tries the roles in a private workspace.
_Avoid_: anonymous account

**Signed-in person**:
Someone from the project's Entra directory, acting in the one role Entra gives them.
_Avoid_: member, account holder

**Team workspace**:
The one workspace that every signed-in person shares. It is never deleted for being idle.
_Avoid_: organization, tenant workspace

**Agent's token**:
The short-lived access token the agent sends with every call. It says the caller is the agent, and that it may read findings and propose drafts.
_Avoid_: API key, agent password

**Activity log**:
What was done in a workspace, in which role, and what was refused.
_Avoid_: audit trail

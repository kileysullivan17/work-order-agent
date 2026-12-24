# Guest Roles Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A guest tries the service as Viewer, Planner or Admin, and the server refuses what each role cannot do.

**Architecture:** The workspace row holds the guest's role. One table in `permissions.py` says which roles may take which action, and one FastAPI dependency enforces it and records refusals. The page asks the API what its role may do and offers only that.

**Tech Stack:** FastAPI, SQLAlchemy 2, Alembic, Jinja2, pytest. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-24-sign-in-and-roles-design.md` (step 1 of its order of work). Steps 2 to 4 get their own plans.

## Global Constraints

- Everything in the Global Constraints of `2026-11-26-version-one.md` holds, the vocabulary scan included.
- A new workspace starts as `planner`, so the eval gate and today's visitors see no change.
- `approvals.actor` stays `planner`; its database check is not loosened.
- The migration only adds, so the revision that is live keeps working on the new schema.

## Review Focus

1. A role is switched, or the workspace reset, while the agent is running: expect 409 and an undisturbed run. Task 2.
2. A refused request: expect the refusal in the activity log even though the request rolls back. Task 1.
3. A second approval of an approved draft: expect no second line in the log. Task 1.
4. A viewer arrives at a workspace with no drafts: expect to be told a planner starts the agent. Task 3.
5. A reset: expect the drafts and work orders of both owners gone, the log kept, and a new run allowed. Task 2.

---

### Task 1: Permissions, enforcement and the activity log

**Files:** create `src/work_order_agent/permissions.py`, `src/work_order_agent/activity.py`, `migrations/versions/20261224_0003_roles.py`, `tests/api/test_roles.py`; modify `models.py`, `api/deps.py` and every router in `api/`.

**Produces:**
- `models.VIEWER`, `models.ADMIN` beside `PLANNER`; `Workspace.role: str`; table `Activity(id, workspace_id, role, action, outcome, detail, at)` with outcome `done` or `refused`.
- `permissions.Action(StrEnum)`: `start_run`, `switch_owner`, `create_draft`, `approve_draft`, `reject_draft`, `read_activity`, `reset_workspace`, `switch_role`.
- `permissions.ROLES_FOR: dict[Action, tuple[str, ...]]`, `may(role, action) -> bool`, `allowed(role) -> list[Action]`, `refusal(action) -> str`. Reading needs a workspace and no permission, since every role may read.
- `activity.record(session, workspace, action, detail=None) -> None`; `activity.refuse(sessions, workspace, action) -> NoReturn` writes in a session of its own, then raises 403.
- `deps.allowed_to(action)`, a dependency returning the `Workspace`.

- [ ] Write `test_roles.py`: a literal copy of the spec's table, one parametrized case for each action and role that sends the real request and expects 403 or not 403; refusals logged; a repeated approval logged once.
- [ ] Run it: fails, no role exists.
- [ ] Implement, then run the whole suite: passes.
- [ ] Commit.

### Task 2: Switch role, read the log, reset

**Files:** modify `api/workspace.py`, `api/schemas.py`, `tests/test_openapi.py`; create `api/activity.py`.

**Produces:** `PUT /api/workspace/role {"role"}`; `POST /api/workspace/reset`; `GET /api/activity`, newest first, 100 at most; `WorkspaceOut.role` and `WorkspaceOut.allowed`.

- [ ] Tests: each endpoint; 409 for a role switch and a reset while a run is in progress; 422 for an unknown role; a reset clears both owners' drafts, work orders and runs, keeps the log and the findings, and leaves other workspaces alone.
- [ ] Implement, run the suite, commit.

### Task 3: The page

**Files:** modify `web/page.py`, `web/view.py`, `web/templates/page.html`, `tests/api/test_page.py`.

**Produces:** `POST /role` and `POST /reset` forms; the header's role switch; an admin panel with the log and the reset; notices for refused actions.

- [ ] Tests: each role sees only what it may do; a refused post says which role it needs; the switch marks the current role; the log is listed for an admin only.
- [ ] Implement, run the suite, look at the page at phone and desktop widths, commit.

### Task 4: Words

**Files:** modify `README.md`, `CONTEXT.md`, `docs/page.png`.

- [ ] Add Role, Viewer, Admin, Guest and Activity log to `CONTEXT.md`; describe roles in the README, with the step 3 limit stated.
- [ ] Ruff, the suite, the container build, the vocabulary scan; open the pull request.

The migration has to reach the service's database before the merge: `uv run alembic upgrade head`.

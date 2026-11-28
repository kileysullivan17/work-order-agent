# Version One Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A maintenance planner sees draft work orders grouped by an agent from one invented inspection campaign on Hill of Towie turbines, ordered by a score calculated in code, and approves, edits or rejects each one.

**Architecture:** One FastAPI service holds the web page, the maintenance API and a LangGraph agent. The agent reaches maintenance data only through a `MaintenanceClient` over the API and stops at an interrupt until the planner decides. Neon Postgres stores maintenance data and agent checkpoints; each visitor works in a private workspace.

**Tech Stack:** Python 3.12, uv, FastAPI, SQLAlchemy 2, Alembic, psycopg 3, LangGraph, langchain-anthropic, Langfuse, pytest, ruff, promptfoo, Docker, GitHub Actions, Google Cloud Run.

**Spec:** `docs/superpowers/specs/2026-11-26-version-one-design.md`, with `CONTEXT.md`, `SESSION-NOTES.md` and `docs/adr/`.

## Global Constraints

- Use the terms in `CONTEXT.md` in code, endpoints, page copy and docs; never the terms it lists under Avoid.
- The turbine make and model appear nowhere. Turbines are `T01` to `T21`. No coordinates, rated power, hub height or rotor diameter in committed data.
- No value from the withheld Validator vocabulary. Before any push that adds findings, severity wording, guidance, prompts, eval cases or page copy, run on Kiley's Mac:
  `python3 -I ~/ask-the-spec/scripts/scan.py "/Users/kileysullivan/Downloads/Claude Downloads/Anomaly Validator/Anomaly Validator - Sanitized" <files>`
  Exit 1 is a hit. Record only the count in the pull request. Never copy the script's output or the archive into this repo.
- Raw Hill of Towie files never enter the repo. Derived data carries the credit line in the spec.
- Secrets only in `.env` (gitignored) and Secret Manager.
- Models are settings: `GROUPING_MODEL` default `claude-haiku-5-5`, `GRADER_MODEL` default `claude-sonnet-5-5`.
- One pull request per numbered task below, branched from `main`. No model identifier or tool attribution beyond the configured commit trailer in commits.
- The model sees priority scores as facts but never sets or changes them; the saved order always comes from code.
- The planner is the visitor holding the workspace cookie, acting through the page. Only a planner request creates an approval; the agent's client has no approve method.

## Review Focus

1. A visitor sends another workspace's draft work order ID to approve: expect 404, and no change. Test in Task 3.
2. The model returns a finding in two groups, omits one, or invents an ID: expect one retry, then one draft per finding flagged ungrouped. Test in Task 6.
3. A turbine has too few normal-operation records for a baseline curve bin: expect the bin dropped and the turbine's coverage reported, not a crash or a silent zero. Test in Task 2.
4. A turbine outperforms its baseline: expect negative lost production in the table and a score that treats it as zero. Tests in Tasks 2 and 5.
5. The planner approves the same draft twice (double click, or resume replay): expect one work order and one approval. Test in Task 3 and Task 6.

---

## File structure

```
pyproject.toml, uv.lock, Dockerfile, .dockerignore, .env.example
.github/workflows/ci.yml            tests and lint (Task 1); container build and deploy (Tasks 1, 9)
src/work_order_agent/
  app.py                            FastAPI app factory, /health
  settings.py                       environment settings
  db.py, models.py                  engine, session, tables            (Task 3)
  workspaces.py                     cookie, seed, expiry               (Task 3)
  api/                              one router per resource            (Task 3)
  client.py                         MaintenanceClient                  (Task 3)
  scoring.py                        priority score                     (Task 5)
  guidance.py                       load and apply operating guidance  (Task 5)
  agent/graph.py, nodes.py, prompts.py, tracing.py                     (Task 6)
  web/                              templates and page routes          (Task 7)
data/
  turbines.csv                      derived lost-production table      (Task 2)
  campaign.json, severity_levels.json, guidance/<owner>.json           (Task 4)
scripts/
  lost_production.py                builds data/turbines.csv           (Task 2)
  scan.sh                           wraps the vocabulary scan          (Task 4)
  gcp-setup.sh                      one-time Google Cloud setup        (Task 9)
migrations/                         Alembic                            (Task 3)
eval/                               promptfoo config, cases, canaries, thresholds.json, gate.py (Task 8)
tests/                              mirrors src/
```

---

### Task 0: Docs (this pull request)

- [ ] Commit the spec and this plan. Run the vocabulary scan on both files; record the count.

### Task 1: Skeleton

**Files:** Create `pyproject.toml`, `uv.lock`, `src/work_order_agent/__init__.py`, `src/work_order_agent/app.py`, `src/work_order_agent/settings.py`, `tests/test_health.py`, `Dockerfile`, `.dockerignore`, `.env.example`, `.github/workflows/ci.yml`, `README.md`. Modify `.gitignore`.

**Interfaces:**
- Produces: `work_order_agent.app.create_app() -> FastAPI`; module-level `app = create_app()`; `GET /health` returns `{"ok": true, "version": <package version>}`; `work_order_agent.settings.Settings` (pydantic-settings) with `database_url: str | None`, `grouping_model`, `grader_model`, `port: int = 8080`; `get_settings()`.

- [ ] **Step 1:** `uv init --package`, Python `>=3.12`; dependencies `fastapi`, `uvicorn[standard]`, `pydantic-settings`; dev group `pytest`, `httpx`, `ruff`. Ruff: line length 100, rules `E,F,I,UP,B`.
- [ ] **Step 2: Failing test** in `tests/test_health.py`:

```python
from fastapi.testclient import TestClient
from work_order_agent.app import create_app


def test_health_reports_ok_and_version():
    r = TestClient(create_app()).get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["version"]


def test_unknown_path_is_404_json():
    r = TestClient(create_app()).get("/nope")
    assert r.status_code == 404
```

- [ ] **Step 3:** Run `uv run pytest -q`; expect failure on import.
- [ ] **Step 4:** Implement `create_app()` and `Settings`. The app must start with no environment variables set.
- [ ] **Step 5:** `uv run pytest -q` passes; `uv run ruff check . && uv run ruff format --check .` clean.
- [ ] **Step 6:** `Dockerfile`: `python:3.12-slim`, uv installs from the lockfile with no dev group, non-root user, `PORT=8080`, a `HEALTHCHECK` on `/health`, `CMD` runs uvicorn on `0.0.0.0:$PORT`. `.dockerignore` excludes `.git`, `.venv`, `tests`, `docs`, `_to_delete`, `.env`.
- [ ] **Step 7:** `.github/workflows/ci.yml`, on push to main and on pull requests. Job `test`: checkout, `astral-sh/setup-uv`, `uv sync --frozen`, ruff check, ruff format check, pytest. Job `container`: `docker build`, run it, poll `/health` up to 30 seconds, fail with `docker logs` unless the body contains `"ok":true`. Permissions `contents: read`.
- [ ] **Step 8:** `README.md`: what the project is in three sentences, how to run tests and the server, the dataset credit, and a pointer to the spec. `.env.example` lists variable names with no values.
- [ ] **Step 9:** Commit, push, open the pull request, confirm both CI jobs pass.

### Task 2: Lost production table

**Files:** Create `scripts/lost_production.py`, `data/turbines.csv`, `data/SOURCE.md`, `tests/test_lost_production.py`.

**Interfaces:**
- Produces: `data/turbines.csv` with columns `turbine_id, baseline_from, baseline_to, assessed_from, assessed_to, records_assessed, expected_mwh, actual_mwh, lost_mwh, lost_pct, farm_curve_lost_pct`. In the script: `power_curve(rows: DataFrame, bin_w=0.5, min_n=10) -> Series` indexed by bin centre; `lost_production(baseline: DataFrame, assessed: DataFrame) -> dict`.
- Consumes: Kiley's cached ten-minute files under `~/Downloads/Claude Downloads/hill-of-towie/data/cache/` (path passed as an argument, never committed). Columns used: `TimeStamp`, `StationId`, `wtc_ActPower_mean`, `wtc_AcWindSp_mean`, `wtc_ScInOper_timeon`. Normal operation is `wtc_ScInOper_timeon >= 590`.

- [ ] Tests on small synthetic frames: a turbine identical to its baseline loses 0; one producing 10 percent less in every bin loses 10 percent; one producing more gives a negative figure; records with `timeon < 590` are ignored; an assessed wind-speed bin with no baseline curve is dropped and counted.
- [ ] Implement, run on the real cache, choose baseline and assessment periods that avoid the dataset's documented upgrade works, and write the table. The pull request description shows the 21 rows and states the periods and why.
- [ ] A test asserts `data/turbines.csv` has exactly 21 rows, IDs `T01` to `T21`, and only the columns above.
- [ ] `data/SOURCE.md` carries the credit line and the method in five sentences.

### Task 3: Maintenance API on Neon

**Files:** Create `db.py`, `models.py`, `workspaces.py`, `api/*.py`, `client.py`, `migrations/`, `tests/api/`. Modify `app.py`, `ci.yml` (Postgres service container), `.env.example`.

**Interfaces:**
- Produces, all under `/api`, all scoped to the caller's workspace cookie:
  - `GET /turbines`, `GET /turbines/{id}`
  - `GET /inspection-findings`, `GET /inspection-findings/{id}`
  - `GET /draft-work-orders`, `POST /draft-work-orders`, `GET /draft-work-orders/{id}`
  - `POST /draft-work-orders/{id}/approve` (optional edits), `POST /draft-work-orders/{id}/reject`: for the planner (the workspace cookie holder, through the page); refused with no workspace cookie, and absent from the agent's client
  - `GET /work-orders`
  - `GET /operating-guidance`, `PUT /workspace/owner`
- Produces: `MaintenanceClient(http: httpx.AsyncClient)` with `list_turbines()`, `list_findings()`, `get_guidance()`, `create_draft_work_order(...)`, `list_draft_work_orders()`. It has no approve or reject method.
- Tests run against Postgres from `TEST_DATABASE_URL` (a service container in CI; a Neon branch locally) and skip with a clear message when it is unset.

- [ ] Tests first: Review Focus 1 and 5; approving creates exactly one work order and one approval with `actor = "planner"`; reject creates no work order; a new cookie gets a freshly seeded workspace; a workspace idle for seven days is removed.
- [ ] Models, first migration, routers, client. OpenAPI descriptions on every endpoint, using `CONTEXT.md` terms.
- [ ] Apply the migration to Neon with the connection string Kiley supplies in `.env`.

### Task 4: Campaign, severity wording, owners

**Files:** Create `data/campaign.json`, `data/severity_levels.json`, `data/guidance/<owner>.json` (two), `scripts/scan.sh`, `tests/test_campaign.py`, `docs/campaign-placement.md`.

- [ ] About thirty findings. Tests: every `turbine_id` exists in `data/turbines.csv`; severity is 1 to 5; IDs unique; one campaign date; at least four findings of level 4 or 5 sit on turbines in the lowest third by `lost_pct`, and at least four of level 1 or 2 sit on turbines in the highest third.
- [ ] `severity_levels.json` holds draft wording with `"status": "draft"`. Kiley changes the status to `approved`, in a commit of their own, once the wording is theirs. While it is `draft`, the page labels the levels "draft wording" (tested in Task 7).
- [ ] Two owners whose guidance differs on at least: which level forces a stop, and the repair-by window per level.
- [ ] `scripts/scan.sh` runs the scan over `data/`, prompts, eval cases and templates. Run it; record the count.
- [ ] `docs/campaign-placement.md`: the placement table and the sentence that the findings are invented and do not cause the measured lost production.

### Task 5: Priority score and guidance rules

**Files:** Create `scoring.py`, `guidance.py`, `tests/test_scoring.py`, `tests/test_guidance.py`, `docs/priority-score.md`.

**Interfaces:**
- Produces: `priority_score(severity_level: int, lost_pct: float) -> float`; `apply_guidance(findings, guidance) -> GuidanceOutcome` with `forced: list[ForcedDraft]`, `repair_by: dict[finding_id, date]`, `groupable: list[finding_id]`.

- [ ] `docs/priority-score.md` proposes the formula with worked examples, including a severe finding on a well-performing turbine and a mild finding on an underperforming one, and the full ranked campaign. The same examples are unit tests with exact expected values.
- [ ] Tests: negative `lost_pct` scores as zero lost production; the score is monotonic in each input; the same finding under the two owners gives different `GuidanceOutcome`s.

### Task 6: Agent

**Files:** Create `agent/graph.py`, `agent/nodes.py`, `agent/prompts.py`, `agent/tracing.py`, `api/runs.py`, `tests/agent/`.

**Interfaces:**
- Consumes: `MaintenanceClient`, `score_findings` (which calls `priority_score`; see Task 5's pull request), `apply_guidance`.
- Produces: `build_graph(client, model, checkpointer) -> CompiledGraph` with nodes `load, score, apply_guidance, group_and_explain, validate, save_drafts, await_planner`; `POST /api/runs` starts a run for the workspace; planner decisions resume it.

- [ ] Tests with a fake model: Review Focus 2 and 5; the run stops at the interrupt with drafts saved and no approvals; forced drafts exist even when the model call fails; the model's input contains scores but the saved order always equals the code's order.
- [ ] Langfuse tracing is off unless both keys are set, and a tracing failure never fails a run. Traces hold finding IDs, scores, groups and token usage; no visitor detail.
- [ ] Daily run cap across workspaces, stored in the database.

### Task 7: Web page

- [ ] Server-rendered page at `/`: draft work orders in priority order with approve, edit and reject, the owner switch, the dataset credit, the invented-findings statement. Tests drive it through the test client. Screenshot in the pull request.

### Task 8: Eval gate

- [ ] `eval/` with promptfoo config, cases, six canaries (three faithful, three each broken in one known way), `thresholds.json`, `gate.py`, following Ask the Spec's `eval/promptfoo/`. Metrics and tolerances as in the spec. First baseline run recorded in `eval/README.md`.

### Task 9: Cloud Run deploy

- [ ] `scripts/gcp-setup.sh` and the deploy job, following Ask the Spec's: keyless sign-in limited to this repo's main branch, a deployer and a runtime service account, secrets `ANTHROPIC_API_KEY`, `DATABASE_URL`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` in Secret Manager.
- [ ] Deploy the revision with no traffic, run the eval gate against the revision URL, move traffic on pass. Then the live check: health, the page, and an approve request with no workspace cookie is refused.

---

Tasks 2 to 9 are specified to the interface level. Each is expanded into steps at the top of its own pull request, because three of them wait on decisions that are Kiley's: the severity wording (Task 4), the score formula (Task 5), and the Google Cloud project (Task 9).

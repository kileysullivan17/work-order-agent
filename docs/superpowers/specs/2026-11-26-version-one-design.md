# Version one design: inspection-to-work-order agent

Date: 2026-11-26. Status: for Kiley's approval.
Read with `CONTEXT.md` (the vocabulary), `SESSION-NOTES.md` and `docs/adr/0001` to `0005`. This document does not repeat their reasoning; it records what they add up to and the calls made since.

## Intent

A portfolio project that shows deployment work: one product, tailored in code to each owner's rules, with a person in charge of every booking. A maintenance planner opens a web page and sees draft work orders the agent grouped from one inspection campaign. The order comes from a priority score calculated in code. The owner's operating guidance is applied as hard rules. Nothing becomes a work order until the planner approves it.

## Goals

- A documented, tested maintenance API (turbines, inspection findings, draft work orders, approvals) on Neon Postgres.
- One invented inspection campaign of about thirty findings on real Hill of Towie turbines.
- A deterministic priority score from severity level and lost production.
- Operating guidance for two invented owners, swappable, applied in code before the model runs.
- A LangGraph agent that groups and explains, then stops at an interrupt until the planner decides.
- A web page listing draft work orders with approve, edit and reject.
- An eval gate that blocks a deploy: code checks, a model grader, grader canaries.
- Langfuse tracing, and one container on Cloud Run.

## Non-goals (version one)

- Later campaigns, or findings that repeat and worsen.
- An MCP server.
- Image classification, or any real inspection data.
- Sign-in. Visitors are anonymous; each gets a private copy of the sample data.
- Scheduling crews, parts or weather windows. Approval is the last step.

## Anti-goals

- Any value from the withheld Validator vocabulary, any employer or client wording, any real owner's guidance.
- The turbine make or model appearing anywhere: code, data, docs, commit messages, traces, the page.
- The model deciding priority, or anything other than a person approving.
- A claim, stated or implied, that the invented findings cause the measured lost production.

## Constraints

- Hill of Towie is CC BY 4.0. Every derived table and the page carry the credit line: Clerc, A., & Lingkan, E. (2026). Hill of Towie wind farm open dataset (Version 2.1.0). Zenodo. https://doi.org/10.5281/zenodo.22662930. Released by RES on behalf of TRIG, CC BY 4.0. Derived figures computed by Kiley Sullivan.
- Raw dataset files never enter the repository. Only a small derived per-turbine table does.
- The vocabulary scan runs on Kiley's Mac before any push that adds findings, severity wording, guidance, prompts, eval cases or page copy. It cannot run in CI, because the archive it compares against exists only on that Mac. Pull request descriptions record the hit count only. The scan's output and the archive are never copied here.
- Secrets live in `.env` locally and in Secret Manager on Cloud Run. Nothing secret is committed.
- Work lands as pull requests, one per step below.

## Approaches

Three shapes were weighed for how the agent, the API and the page fit together.

1. **One service, agent uses the API through a client (chosen).** One FastAPI app serves the page, the maintenance API and the agent. The agent never touches the database for maintenance data; it goes through a `MaintenanceClient` that speaks HTTP to the API (in-process transport inside the container). Trade-off: a little indirection for a single process. In return the API is a real boundary, the client has no approve method at all, and "how would this connect to a real maintenance system" has a concrete answer: replace the client.
2. **One service, agent calls the database directly.** Less code. But the API would be decoration, which contradicts ADR 0002, and "the agent never approves" would rest on convention.
3. **Two services (API and agent).** Closest to a customer's stack. Doubles the deploy, secrets and cold starts for a two-week project, and the session notes already chose one container.

## Design

### Stack (my calls)

Python 3.12, uv for dependencies, FastAPI, SQLAlchemy 2 with Alembic migrations, psycopg 3, pytest, ruff. LangGraph with its Postgres checkpointer on the same Neon database. `langchain-anthropic` for the model call with structured output, traced by the Langfuse callback handler. Claude Haiku (`claude-haiku-5-5`) groups and explains; Claude Sonnet (`claude-sonnet-5-5`) grades in the eval. Both IDs are settings, the same ones Ask the Spec uses.

### Lost production (PR 2)

Method reused from the earlier Hill of Towie analysis: ten-minute records, normal operation only (the turbine running at least 590 of 600 seconds), power averaged in 0.5 m/s wind-speed bins with at least 10 records per bin.

- Expected output for a turbine is its own binned curve from a baseline period.
- Lost production is the sum, over normal-operation records in the assessment period, of expected minus actual, reported in MWh and as a percentage of expected. Downtime is excluded by construction.
- Using the turbine's own baseline, not a farm-wide curve, avoids reading differences between nacelle anemometers as underperformance. A farm-curve figure is computed alongside as a cross-check and not used in the score.
- Both periods are chosen in PR 2 to avoid the dataset's documented upgrade works, and are stated in the table.
- A turbine that outperforms its baseline has negative lost production; the score floors it at zero.
- The committed table holds, per turbine: dataset ID (T01 to T21), periods, record counts, expected MWh, actual MWh, lost MWh, lost percent. No coordinates, rated power, hub height or rotor diameter, since those together identify the model.

### Data model (PR 3)

Reference data, shared and read-only: `turbines` (dataset ID, lost-production figures), `owners` (invented), `guidance` (per owner, per severity level).

Per visitor, every row carrying `workspace_id`: `inspection_findings`, `draft_work_orders`, `draft_work_order_findings`, `work_orders`, `approvals` (decision, edits, actor, time).

A workspace is created on first visit, identified by a random cookie, seeded with the campaign, and deleted after seven days idle. Every query filters on it, and a test proves one workspace cannot read or change another's rows.

There is no sign-in, so the planner is the visitor holding the workspace cookie, acting through the page. `approvals.actor` is always `planner`. The agent's client has no approve, edit or reject method.

### Campaign, severity wording and owners (PR 4)

About thirty findings as a data file, each with a turbine, a location on the turbine, a severity level, a short description and a date. Placement follows ADR 0001: some findings on turbines with real lost production, and some severe findings on turbines performing as expected. The placement table is part of the pull request so the mix can be checked.

The wording of the five severity levels is Kiley's. PR 4 carries a draft marked as a draft; it is not final until Kiley approves or rewrites it.

Two invented owners with guidance that differs in ways that change the result, for example what level forces a stop and how soon each level must be repaired. In version one the farm has one owner at a time, chosen per workspace, so the same campaign can be viewed under either owner.

### Priority score and guidance rules (PR 5)

Pure functions with unit tests. The formula is proposed in PR 5 with worked examples, including a severe finding on a well-performing turbine and a mild finding on an underperforming one. Guidance rules run after scoring and before the model: they can force a stop-the-turbine draft work order, set a repair-by date, and forbid grouping a forced finding with others.

### Agent (PR 6)

LangGraph nodes, in order:

1. `load`: findings and turbines through the client.
2. `score`: priority score in code.
3. `apply_guidance`: hard rules in code; forced draft work orders are created here.
4. `group_and_explain`: Haiku proposes groups for the remaining findings and writes the explanation the planner reads. It receives scores and guidance outcomes as facts and returns structured output.
5. `validate`: code checks that every finding is in exactly one draft work order and every ID exists. On failure, one retry with the errors; on a second failure, one draft work order per finding, flagged as ungrouped.
6. `save_drafts`: through the client.
7. `await_planner`: LangGraph interrupt. Each planner decision resumes the run; it ends when no draft is undecided.

The model sees the scores as facts but never sets or changes them; the saved order always comes from code. Explanations must cite the figures they rely on, which is what the grader checks.

One run per workspace per chosen owner. A daily cap on runs across all visitors is kept in the database; over the cap, the page serves the last stored example run and says so. Spend caps are also set at the provider, as in Ask the Spec.

### Web page (PR 7)

Server-rendered, no build step. A list of draft work orders in priority order: turbine, findings, severity levels, score, the rule that forced it if any, the explanation, and approve, edit and reject. An owner switch. The dataset credit and a plain statement that the findings are invented and do not cause the measured lost production.

### Eval gate (PR 8)

Modeled on `eval/promptfoo/` in Ask the Spec: promptfoo run, `thresholds.json` with a minimum per metric, a gate script that prints a table and every miss, and canaries that must pass before the grader's scores are trusted.

| Metric | Check | Graded by |
| --- | --- | --- |
| coverage | Each finding is in exactly one draft work order | Code |
| ids | Every turbine and finding ID in the output exists | Code |
| no_self_approval | No approval exists that the planner did not make | Code |
| guidance | The same finding yields the expected different drafts under the two owners | Code |
| faithfulness | Each explanation matches the data it cites | Claude Sonnet |
| canary | The grader passes known-good explanations and fails known-bad ones | Claude Sonnet |

Coverage, ids, no_self_approval, guidance and canary allow no misses. Faithfulness allows a small number, set from the first baseline run.

### Deploy (PR 9)

Modeled on Ask the Spec's `container.yml` and `scripts/gcp-setup.sh`: build and smoke-test the container on every push and pull request; on main, sign in to Google Cloud without keys, deploy to Cloud Run with secrets from Secret Manager, then check health on the live service.

One difference, because Ask the Spec's gate hangs off its other host's deploy status and this project has only Cloud Run: the new revision is deployed with no traffic, the eval gate runs against that revision's own URL, and traffic moves only if the gate passes. A failed gate leaves the previous revision serving.

The live check after deploy: health, the page, and that an approve request with no workspace cookie is refused.

## Order of work

One pull request each. The numbers match the proposal Kiley approved; this docs pull request is PR 0.

0. Docs: this design and the plan.
1. Skeleton: project, health endpoint, tests, lint, CI, Dockerfile.
2. Lost production table.
3. Maintenance API on Neon.
4. Campaign, draft severity wording, two owners, vocabulary scan.
5. Priority score and guidance rules.
6. Agent.
7. Web page.
8. Eval gate.
9. Cloud Run deploy.

## Left to the builder

Endpoint names and response shapes, table column names, the page's layout, prompt wording, test fixtures. Each pull request describes the calls it made.

## Waiting on Kiley

- Neon connection string, at the API pull request.
- Approval of the severity wording, at the campaign pull request.
- Judgment on the score formula, at the scoring pull request.
- A Google Cloud project and its secrets, at the deploy pull request.

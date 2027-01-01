# Inspection-to-work-order agent

An agent that turns the inspection findings from one inspection campaign into draft work orders for a maintenance planner. A priority score calculated in code sets the order, each turbine owner's operating guidance is applied as hard rules, and nothing becomes a work order until the planner approves it.

Version one is in progress. The design is in [docs/superpowers/specs](docs/superpowers/specs/2026-11-26-version-one-design.md), the decisions behind it in [docs/adr](docs/adr), and the vocabulary in [CONTEXT.md](CONTEXT.md).

## Run it

Needs [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run pytest
uv run uvicorn work_order_agent.app:app --port 8080
```

Or as a container:

```
docker build -t work-order-agent .
docker run -p 8080:8080 work-order-agent
```

`GET /health` answers `{"ok": true, "version": "..."}`. Settings are read from the environment or a local `.env`; `.env.example` lists them.

## Maintenance API

The API under `/api` holds turbines, inspection findings, draft work orders, work orders and operating guidance; `/docs` describes every endpoint. It needs Postgres:

```
cp .env.example .env                      # then set DATABASE_URL and TEST_DATABASE_URL
uv run alembic upgrade head               # create the tables
uv run python -m work_order_agent.seed    # load the turbines, owners and campaign
```

No sign-in is needed. `POST /api/workspace` gives each visitor a private copy of the sample data, found by a cookie and deleted after seven days unused. Only the maintenance planner's request approves a draft work order; the API refuses the agent's token there.

### Roles

A guest tries the service as a viewer, a planner or an admin, and starts as a planner. `PUT /api/workspace/role` switches. The API checks the role on every request and answers 403 when it may not act, whatever the page shows.

| | Viewer | Planner | Admin | Agent |
| --- | --- | --- | --- | --- |
| Read findings, guidance, drafts and work orders | Yes | Yes | Yes | Yes |
| Start a run of the agent | No | Yes | No | No |
| Switch the owner | No | Yes | Yes | No |
| Create a draft | No | No | No | Yes |
| Approve, edit or reject a draft | No | Yes | No | No |
| Read the activity log | No | No | Yes | No |
| Reset the workspace | No | No | Yes | No |

`src/work_order_agent/permissions.py` holds the table, and `tests/api/test_roles.py` sends a real request for every endpoint in every role, the agent's included. The activity log records what was done and what was refused.

### Sign in with Microsoft

People in the project's Microsoft Entra ID directory can sign in from the page. They share one team workspace, and act in the one role Entra gives them: nothing on the page or in the API changes it, and the activity log names them. Someone with no role is refused. A sign-in lasts eight hours. Guests need none of this.

`src/work_order_agent/entra.py` does it with OpenID Connect: the authorization code flow with PKCE, then a check of the ID token's signature, issuer, audience, directory, expiry and nonce. The service holds no client secret. On Cloud Run it proves itself with the identity token Google gives its service account, which the app registration in Entra trusts. [Decision record 6](docs/adr/0006-sign-in-with-entra-and-no-client-secret.md) says why. The person's name and Entra object ID are stored; the email address is not.

`ENTRA_TENANT_ID`, `ENTRA_CLIENT_ID` and `ENTRA_REDIRECT_URI` turn sign-in on. Leave them empty and everyone is a guest. The tests use a stand-in for Entra that signs real tokens with its own key, so they never call Microsoft.

### The agent's credentials

The agent is an application of its own to the API, and never holds the planner's cookie. With every call it sends a short-lived access token and the ID of its run. The token says who is calling and what it was granted (`Findings.Read` and `Drafts.Propose`); the run says which workspace it may touch, and only while the run is open. An approval sent with the token gets a 403 and a line in the activity log.

In the deployed service the token comes from Microsoft Entra ID through the OAuth 2.0 client credentials flow, again with no client secret. The API checks its signature, issuer, audience, directory, expiry, the application it was issued to, and its grants. `ENTRA_AGENT_CLIENT_ID` turns this on. Without it, the service issues the same kind of token with a key that never leaves the process, so the checks are the same on your own machine and in the tests. The code is in `src/work_order_agent/agent_identity.py`, and [decision record 7](docs/adr/0007-the-agent-has-its-own-credentials.md) says why.

The API tests run against `TEST_DATABASE_URL`, which they empty and rebuild, and are skipped when it is unset.

## The page

`/` is the maintenance planner's page: server-rendered HTML with plain forms and no build step.

- It lists the draft work orders in the order the API gives them: those that stop a turbine first, then by priority score.
- Each one shows its turbine, its inspection findings with their severity levels, the priority score, the operating guidance that forced it if any, and the agent's explanation.
- The planner approves, edits and approves, or rejects. Only what the planner changed in the form is recorded as an edit.
- The switch in the header changes the role. The page offers only what the API says that role may do.
- The owner switch shows the same inspection campaign under the other owner's operating guidance.
- The page carries the dataset credit and says that the inspection findings are invented.

The page keeps no logic of its own about the maintenance data. Every read and every decision goes through the maintenance API with the visitor's workspace cookie, so the page can do only what an API caller holding that cookie can do. The first visit starts a workspace; each visit renews its cookie.

To try it on your own machine over plain HTTP, set `COOKIE_SECURE=false`.

![The page as a guest planner: the role switch, the Microsoft sign-in button, and draft work orders under one owner](docs/page.png)

## The eval gate

`eval/run.sh` runs the agent under each owner against a running service and decides pass or fail: code checks on the draft work orders, a second model that checks each explanation against its data, and six canaries that test that second model first. See [eval/README.md](eval/README.md) for the metrics, the thresholds and the baseline.

## The agent

`POST /api/runs` starts a run for the caller's workspace under its current owner. The run is a LangGraph graph (`src/work_order_agent/agent/`):

1. `load`: the inspection findings, turbines and operating guidance, through `MaintenanceClient`.
2. `score`: the priority score, in code.
3. `apply_guidance`: the operating guidance, in code. A finding that stops its turbine gets a draft work order of its own here, before any model is asked.
4. `group_and_explain`: the grouping model proposes groups for the rest and explains each one. It is given the scores as facts and has no way to set one.
5. `validate`: code checks that every finding is in exactly one group and every ID exists. A bad answer gets one retry; a second gives one draft for each finding, flagged ungrouped.
6. `save_drafts`: through the client.
7. `await_planner`: the run stops. Each approval or rejection resumes it, and it ends when no draft is undecided.

Draft work orders that stop a turbine are listed first, then the highest priority score. The run never decides a draft.

Settings, all optional:

- `MODEL_PROVIDER` (default `anthropic`): set to `bedrock` to call the grouping model on Amazon Bedrock, with no AWS access key. [docs/aws.md](docs/aws.md) says how it works and how to set it up.
- `ANTHROPIC_API_KEY`: without it no model is called, and every finding the guidance did not force gets a draft of its own.
- `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`: tracing is off unless both are set. A trace holds finding IDs, scores, groups and token usage, and nothing about the visitor.
- `DAILY_RUN_CAP` (default 50): runs that may ask the model in one day, across all visitors. Past it, a run uses the groups of the stored example run and says so. The example is the last run that passed the eval gate; a visitor's run is never stored.
- `EVAL_GATE_KEY` (unset by default): the key the eval gate sends with its runs. They take no place under the cap, and they alone can become the stored example, when the gate passes. See `eval/README.md`.

## Deploy

Every push to `main` that passes CI is deployed to Google Cloud Run in `us-west1` by the `deploy` job in `.github/workflows/ci.yml`:

1. Cloud Build builds the image.
2. The new revision is deployed with no traffic, under the tag `candidate`.
3. The eval gate runs against that revision. Its runs take no place under visitors' daily cap.
4. If the gate passes, its two runs become the stored example and traffic moves to the new revision. If it fails, the job fails and visitors stay on the revision they had.
5. The live service is checked: health, the page, and an approval with no workspace cookie is refused.

`scripts/gcp-setup.sh` does the one-time setup: keyless sign-in from GitHub Actions limited to this repository's main branch, a deployer and a runtime service account, and five secrets in Secret Manager. Migrations are not applied by the deploy; apply them to the service database first.

An AWS Lambda function is ready to check the live service every hour and email when a check fails; `bash aws/deploy.sh` sets it up. See [docs/aws.md](docs/aws.md).

## Data

The inspection findings are invented and do not cause the measured lost production. `docs/campaign-placement.md` shows which turbine each one sits on and why. `docs/priority-score.md` proposes the priority score that orders them, with worked examples and the whole campaign in order.

- `data/campaign.json`: one inspection campaign of 30 inspection findings.
- `data/severity_levels.json`: the wording of the five severity levels. Kiley approved it; while a file like it is marked `draft`, the page says the wording is not final.
- `data/guidance/`: the operating guidance of two invented owners, which differ on which severity level stops the turbine and on how soon each level must be repaired.
- `scripts/scan.sh`: checks the wording in these files before a push. It runs only on the machine that holds the scanner, not in CI.

The turbines and their production history come from an open dataset:

Clerc, A., & Lingkan, E. (2026). Hill of Towie wind farm open dataset (Version 2.1.0) [Dataset]. Zenodo. https://doi.org/10.5281/zenodo.22662930. Released by RES on behalf of TRIG under CC BY 4.0. Derived figures computed by Kiley Sullivan.

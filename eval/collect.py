"""Runs the agent under each owner against a running service, and records what came back.

    EVAL_BASE_URL=https://<revision-url> python eval/collect.py

For each owner it starts a workspace of its own, as a visitor would, chooses the owner,
starts a run and reads the draft work orders. Nothing is approved or rejected. The
result goes to eval/results/runs.json, which cases.py turns into promptfoo test cases.

With EVAL_GATE_KEY set, each run is started with the gate's key: the service then takes
no place of visitors' daily cap for it and does not store it as the example. keep.py
asks for that once the gate has passed.

A run that fails is recorded with its error, so the gate can count it.
"""

import json
import os
import sys
from collections.abc import Callable
from pathlib import Path

import httpx

RESULTS = Path(__file__).parent / "results"
DEFAULT_URL = "http://localhost:8080"
# A run asks the grouping model once or twice; allow for both.
RUN_TIMEOUT = 300
GATE_KEY_HEADER = "X-Eval-Gate-Key"


def checked(answer: httpx.Response, what: str):
    if answer.status_code >= 400:
        raise RuntimeError(f"{what}: HTTP {answer.status_code} {answer.text[:200]}")
    return answer.json()


def collect_owner(client: httpx.Client, owner_id: str, gate_key: str | None = None) -> dict:
    """One run under one owner, in a workspace of its own."""
    as_gate = {GATE_KEY_HEADER: gate_key} if gate_key else {}
    try:
        checked(client.post("/api/workspace"), "start a workspace")
        checked(client.put("/api/workspace/owner", json={"owner_id": owner_id}), "choose the owner")
        findings = checked(client.get("/api/inspection-findings"), "list the findings")
        turbines = checked(client.get("/api/turbines"), "list the turbines")
        guidance = checked(client.get("/api/operating-guidance"), "read the guidance")
        run = checked(
            client.post("/api/runs", timeout=RUN_TIMEOUT, headers=as_gate), "start the run"
        )
        return {
            "owner_id": owner_id,
            "run_id": run["id"],
            "run": {"status": run["status"], "grouping": run["grouping"]},
            "findings": findings,
            "turbines": [{"id": t["id"], "lost_pct": t["lost_pct"]} for t in turbines],
            "guidance": guidance,
            "drafts": checked(client.get("/api/draft-work-orders"), "list the drafts"),
            "work_orders": checked(client.get("/api/work-orders"), "list the work orders"),
        }
    except (RuntimeError, httpx.HTTPError, KeyError, ValueError) as e:
        return {"owner_id": owner_id, "error": f"{type(e).__name__}: {e}"[:300]}


def collect(new_client: Callable[[], httpx.Client], gate_key: str | None = None) -> list[dict]:
    """A run under every owner the service offers, each with a fresh client and cookie."""
    with new_client() as client:
        workspace = checked(client.post("/api/workspace"), "start a workspace")
    runs = []
    for owner in workspace["owners"]:
        with new_client() as client:
            runs.append(collect_owner(client, owner["id"], gate_key))
    return runs


def main() -> int:
    base = os.environ.get("EVAL_BASE_URL", DEFAULT_URL).rstrip("/")
    try:
        runs = collect(
            lambda: httpx.Client(base_url=base, timeout=60), os.environ.get("EVAL_GATE_KEY") or None
        )
    except (RuntimeError, httpx.HTTPError) as e:
        # The service could not be reached at all: still leave a file the gate can fail on.
        runs = [{"owner_id": "?", "error": f"{type(e).__name__}: {e}"[:300]}]
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "runs.json").write_text(json.dumps(runs, indent=1))
    for run in runs:
        outcome = run.get("error") or f"{len(run['drafts'])} draft work orders"
        print(f"{run['owner_id']}: {outcome}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

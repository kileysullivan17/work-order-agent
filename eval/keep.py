"""Has the service keep the gate's runs as the stored example for each owner.

    EVAL_BASE_URL=https://<revision-url> EVAL_GATE_KEY=... python eval/keep.py

run.sh calls this only after gate.py has passed, so the example a visitor is served once
the day's limit is reached always comes from a run that passed the gate or from a
visitor's own run, never from a gate run that failed.
"""

import json
import os
import sys
from collections.abc import Callable

import httpx
from collect import DEFAULT_URL, GATE_KEY_HEADER, RESULTS, checked


def keep(new_client: Callable[[], httpx.Client], runs: list[dict], gate_key: str) -> list[str]:
    """Ask for each collected run to be kept; returns the owners it was done for."""
    kept = []
    with new_client() as client:
        for run in runs:
            answer = client.post(
                f"/api/runs/{run['run_id']}/example", headers={GATE_KEY_HEADER: gate_key}
            )
            if answer.status_code >= 400:
                checked(answer, f"keep the run under {run['owner_id']} as the example")
            kept.append(run["owner_id"])
    return kept


def main() -> int:
    base = os.environ.get("EVAL_BASE_URL", DEFAULT_URL).rstrip("/")
    runs = json.loads((RESULTS / "runs.json").read_text())
    try:
        kept = keep(
            lambda: httpx.Client(base_url=base, timeout=60), runs, os.environ["EVAL_GATE_KEY"]
        )
    except (RuntimeError, httpx.HTTPError, KeyError) as e:
        print(
            f"The stored example was not replaced: {type(e).__name__}: {e}"[:300], file=sys.stderr
        )
        return 1
    print(f"Stored as the example: {', '.join(kept)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

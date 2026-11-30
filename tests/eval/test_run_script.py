"""eval/run.sh refuses to run against a deployed service as a visitor would."""

import os
import subprocess
from pathlib import Path

RUN = Path(__file__).parent.parent.parent / "eval" / "run.sh"


def test_against_a_deployed_service_the_gate_key_is_required():
    env = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ.get("HOME", ""),
        "ANTHROPIC_API_KEY": "not-a-real-key",
        "EVAL_BASE_URL": "https://revision.example.invalid",
        "EVAL_GATE_KEY": "",
    }
    done = subprocess.run(["bash", str(RUN)], env=env, capture_output=True, text=True, timeout=30)
    assert done.returncode == 2
    assert "EVAL_GATE_KEY is not set" in done.stderr

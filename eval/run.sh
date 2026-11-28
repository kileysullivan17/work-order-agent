#!/usr/bin/env bash
# The eval gate, end to end:
#   1. canaries: the grader must judge six prepared explanations correctly
#   2. collect:  run the agent under each owner against EVAL_BASE_URL
#   3. eval:     code checks on each run, the grader on each explanation
#   4. gate:     pass or fail against thresholds.json
#
#   eval/run.sh             all four steps
#   eval/run.sh canaries    step 1 alone
#
# Needs ANTHROPIC_API_KEY in the environment for the grader (it is read from .env here
# if it is not set, without printing it), Node for promptfoo, and the project's Python.
set -euo pipefail

cd "$(dirname "$0")/.."
PROMPTFOO="promptfoo@0.126.0"
OUT=eval/results
mkdir -p "$OUT"

if [ -z "${ANTHROPIC_API_KEY:-}" ] && [ -f .env ]; then
  ANTHROPIC_API_KEY="$(grep -E '^(export )?ANTHROPIC_API_KEY=' .env | head -1 | cut -d= -f2- | tr -d "\"'\r" || true)"
  export ANTHROPIC_API_KEY
fi
if [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  echo "ANTHROPIC_API_KEY is not set; the grader cannot run." >&2
  exit 2
fi

# promptfoo runs the Python checks and case builders with this interpreter.
export PROMPTFOO_PYTHON="${PROMPTFOO_PYTHON:-$PWD/.venv/bin/python}"
export PROMPTFOO_DISABLE_TELEMETRY=1 PROMPTFOO_DISABLE_UPDATE=1
# The gate decides, not promptfoo's own pass rate.
export PROMPTFOO_PASS_RATE_THRESHOLD=0

pf() { npx -y "$PROMPTFOO" eval --no-cache --no-progress-bar --no-table "$@"; }

pf -c eval/canaries.yaml -o "$OUT/canaries.json"
# The canaries decide first: a grader that judges them wrongly is not asked anything else.
if ! "$PROMPTFOO_PYTHON" eval/gate.py --only=canary "$OUT/canaries.json"; then
  echo "The grader judged its canaries wrongly; stopping before the main run." >&2
  exit 1
fi
if [ "${1:-}" = "canaries" ]; then
  exit 0
fi

"$PROMPTFOO_PYTHON" eval/collect.py
pf -c eval/promptfooconfig.yaml -o "$OUT/run.json"
exec "$PROMPTFOO_PYTHON" eval/gate.py --runs="$OUT/runs.json" "$OUT/canaries.json" "$OUT/run.json"

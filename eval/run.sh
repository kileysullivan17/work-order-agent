#!/usr/bin/env bash
# The eval gate, end to end:
#   1. canaries: the grader must judge six prepared explanations correctly
#   2. collect:  run the agent under each owner against EVAL_BASE_URL
#   3. eval:     code checks on each run, the grader on each explanation (and once more
#                on any explanation it gave no verdict on)
#   4. gate:     pass or fail against thresholds.json
#
#   eval/run.sh             all four steps
#   eval/run.sh canaries    step 1 alone
#
# Against a deployed service EVAL_GATE_KEY must be set: the runs then take no place of
# visitors' daily cap, and are stored as the example only if the gate passes (step 5,
# keep). Against localhost it may be left out; the runs then count as a visitor's.
#
# Needs ANTHROPIC_API_KEY in the environment for the grader (it is read from .env here
# if it is not set, without printing it), Node for promptfoo, and the project's Python.
set -euo pipefail

cd "$(dirname "$0")/.."
PROMPTFOO="promptfoo@0.126.0"
OUT=eval/results
mkdir -p "$OUT"

case "${EVAL_BASE_URL:-http://localhost:8080}" in
  http://localhost*|http://127.0.0.1*) ;;
  *)
    if [ -z "${EVAL_GATE_KEY:-}" ]; then
      echo "EVAL_GATE_KEY is not set; without it the gate would use visitors' daily cap." >&2
      exit 2
    fi
    ;;
esac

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
# The grader sometimes answers without a verdict. Those explanations, and only those, are
# graded once more; one with no verdict both times is a miss.
AGAIN=""
rm -f "$OUT/run-again.json"
"$PROMPTFOO_PYTHON" eval/gate.py --no-verdict "$OUT/run.json" > "$OUT/no-verdict.json"
if [ "$(cat "$OUT/no-verdict.json")" != "[]" ]; then
  echo "The grader gave no verdict on $(cat "$OUT/no-verdict.json"); grading again, once." >&2
  EVAL_ONLY="$PWD/$OUT/no-verdict.json" pf -c eval/promptfooconfig.yaml -o "$OUT/run-again.json"
  AGAIN="$OUT/run-again.json"
fi
"$PROMPTFOO_PYTHON" eval/gate.py --runs="$OUT/runs.json" ${AGAIN:+--retry="$AGAIN"} \
  "$OUT/canaries.json" "$OUT/run.json"
# Only a run that passed is kept as the stored example.
if [ -n "${EVAL_GATE_KEY:-}" ]; then
  "$PROMPTFOO_PYTHON" eval/keep.py
fi

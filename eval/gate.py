"""Decides pass or fail for a promptfoo run against thresholds.json.

    python eval/gate.py <canaries.json> <run.json>
    python eval/gate.py --only=canary <canaries.json>

Prints a table with one row for each metric (also to the GitHub job summary when run in
Actions), lists every miss with why it missed, and exits 1 if any metric is below what
thresholds.json asks or any case errored before it was scored. Promptfoo's own exit
code is not used.
"""

import json
import os
import sys
from pathlib import Path

THRESHOLDS = Path(__file__).parent / "thresholds.json"


def first_line(text: str | None) -> str:
    return (text or "").strip().split("\n")[0]


def explanation_of(row: dict) -> str:
    """The explanation a faithfulness case graded, if the case holds one."""
    canned = (row.get("vars") or {}).get("canned") or ""
    if not canned.startswith("EXPLANATION:\n"):
        return ""
    return canned.removeprefix("EXPLANATION:\n").split("\n\nDATA:\n")[0].strip()


def decide(files: list, thresholds: dict) -> tuple[bool, str]:
    """Whether the gate passes, and the report to show."""
    rows = [r for f in files for r in json.loads(Path(f).read_text())["results"]["results"]]
    tally: dict[str, dict] = {}
    misses, errors = [], []
    for row in rows:
        case_id = (row.get("vars") or {}).get("id", "?")
        components = (row.get("gradingResult") or {}).get("componentResults") or []
        # A case that errored before any check ran was never scored on any metric.
        if row.get("error") and not components:
            errors.append((case_id, first_line(row["error"])))
            continue
        for component in components:
            metric = (component.get("assertion") or {}).get("metric")
            if not metric:
                continue
            counted = tally.setdefault(metric, {"passed": 0, "scored": 0})
            counted["scored"] += 1
            if component.get("pass"):
                counted["passed"] += 1
            else:
                misses.append((case_id, metric, first_line(component.get("reason")), row))

    failed = False
    table = ["| Metric | Passed | Minimum | Result |", "| --- | --- | --- | --- |"]
    for metric, wanted in thresholds.items():
        if not isinstance(wanted, dict):
            continue
        got = tally.get(metric, {"passed": 0, "scored": 0})
        if "max_misses" in wanted:
            # The number of explanations varies from run to run, so this one is a ceiling
            # on misses, not a floor on passes.
            n = wanted["max_misses"]
            ok = got["scored"] > 0 and got["scored"] - got["passed"] <= n
            of, least = got["scored"], f"at most {n} miss{'' if n == 1 else 'es'}"
        else:
            ok = got["passed"] >= wanted["min"]
            of, least = wanted["of"], str(wanted["min"])
        failed = failed or not ok
        table.append(
            f"| {metric} | {got['passed']} of {of} | {least} | {'pass' if ok else 'FAIL'} |"
        )
    if len(errors) > thresholds.get("max_errors", 0):
        failed = True

    report = [f"## Eval gate: {'FAILED' if failed else 'passed'}", "", *table]
    if errors:
        n = len(errors)
        report += [
            "",
            f"**{n} case{' errored and was' if n == 1 else 's errored and were'} not scored:**",
        ]
        report += [f"- {case_id}: {error}" for case_id, error in errors]
    if misses:
        report += ["", "**Misses:**"]
        for case_id, metric, reason, row in misses:
            report.append(f"- {case_id} ({metric}): {reason}")
            if metric == "faithfulness" and explanation_of(row):
                report.append(f"  - Explanation: {explanation_of(row)}")
    return not failed, "\n".join(report)


def main(files: list[str], thresholds: Path = THRESHOLDS) -> int:
    # --only=canary judges one metric alone, for running the canaries by themselves.
    only = [a.removeprefix("--only=") for a in files if a.startswith("--only=")]
    files = [a for a in files if not a.startswith("--only=")]
    if not files:
        print("Usage: python eval/gate.py <promptfoo-output.json> [more.json]", file=sys.stderr)
        return 2
    wanted = json.loads(Path(thresholds).read_text())
    if only:
        wanted = {k: v for k, v in wanted.items() if k in only or not isinstance(v, dict)}
    passed, report = decide(files, wanted)
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(report + "\n")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

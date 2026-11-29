"""Decides pass or fail for a promptfoo run against thresholds.json.

    python eval/gate.py <canaries.json> <run.json>
    python eval/gate.py --runs=<runs.json> <canaries.json> <run.json>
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


def collected_explanations(runs: Path) -> int:
    """How many draft work orders collect.py recorded: one explanation each."""
    return sum(len(run.get("drafts", [])) for run in json.loads(Path(runs).read_text()))


def decide(
    files: list, thresholds: dict, runs: Path | None = None, strict: bool = True
) -> tuple[bool, str]:
    """Whether the gate passes, and the report to show.

    `runs` is collect.py's file; with it, every explanation collected must have been
    graded. `strict` also fails the gate on a failed check that no threshold covers.
    """
    rows = [r for f in files for r in json.loads(Path(f).read_text())["results"]["results"]]
    tally: dict[str, dict] = {}
    misses, errors, unnamed = [], [], 0
    for row in rows:
        case_id = (row.get("vars") or {}).get("id", "?")
        components = (row.get("gradingResult") or {}).get("componentResults") or []
        # A case that errored before any check ran was never scored on any metric.
        if row.get("error") and not components:
            errors.append((case_id, first_line(row["error"])))
            continue
        for component in components:
            metric = (component.get("assertion") or {}).get("metric")
            if metric:
                counted = tally.setdefault(metric, {"passed": 0, "scored": 0})
                counted["scored"] += 1
                if component.get("pass"):
                    counted["passed"] += 1
            if not component.get("pass"):
                unnamed += not metric
                reason = first_line(component.get("reason"))
                misses.append((case_id, metric or "no metric", reason, row))

    failed = False
    table = ["| Metric | Passed | Minimum | Result |", "| --- | --- | --- | --- |"]
    for metric, wanted in thresholds.items():
        if not isinstance(wanted, dict):
            continue
        got = tally.get(metric, {"passed": 0, "scored": 0})
        if "max_misses" in wanted:
            # The number of explanations varies from run to run, so this one is a ceiling
            # on misses, not a floor on passes. Every explanation collected must be graded.
            n = wanted["max_misses"]
            expected = collected_explanations(runs) if runs else got["scored"]
            ok = 0 < got["scored"] == expected and got["scored"] - got["passed"] <= n
            count = f"{got['passed']} of {got['scored']}"
            if expected != got["scored"]:
                count += f" ({expected} collected)"
            least = f"at most {n} miss{'' if n == 1 else 'es'}"
        else:
            # Exactly the expected number of cases must be scored: one extra case, or a
            # file read twice, must not make up for a miss.
            ok = got["scored"] == wanted["of"] and got["passed"] >= wanted["min"]
            count = f"{got['passed']} of {wanted['of']}"
            if got["scored"] != wanted["of"] and got["scored"]:
                count = f"{got['passed']} of {got['scored']} scored ({wanted['of']} expected)"
            least = str(wanted["min"])
        failed = failed or not ok
        table.append(f"| {metric} | {count} | {least} | {'pass' if ok else 'FAIL'} |")
    if len(errors) > thresholds.get("max_errors", 0):
        failed = True
    unjudged = [m for m in tally if not isinstance(thresholds.get(m), dict)] if strict else []
    if unjudged or (strict and unnamed):
        failed = True

    report = [f"## Eval gate: {'FAILED' if failed else 'passed'}", "", *table]
    if unjudged:
        report += ["", "**Not judged:**"]
        report += [f"- {metric}: scored but has no threshold" for metric in unjudged]
    if errors:
        n = len(errors)
        were = " errored and was" if n == 1 else "s errored and were"
        report += ["", f"**{n} case{were} not scored:**"]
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
    # --runs=<runs.json> makes sure every explanation collected was graded.
    only = [a.removeprefix("--only=") for a in files if a.startswith("--only=")]
    runs = [a.removeprefix("--runs=") for a in files if a.startswith("--runs=")]
    files = [a for a in files if not a.startswith("--")]
    if not files:
        print("Usage: python eval/gate.py <promptfoo-output.json> [more.json]", file=sys.stderr)
        return 2
    wanted = json.loads(Path(thresholds).read_text())
    unknown = [m for m in only if not isinstance(wanted.get(m), dict)]
    if unknown:
        print(f"No such metric in thresholds.json: {', '.join(unknown)}", file=sys.stderr)
        return 2
    if only:
        wanted = {k: v for k, v in wanted.items() if k in only or not isinstance(v, dict)}
    passed, report = decide(files, wanted, runs=runs[0] if runs else None, strict=not only)
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(report + "\n")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

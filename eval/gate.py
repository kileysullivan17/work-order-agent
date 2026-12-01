"""Decides pass or fail for a promptfoo run against thresholds.json.

    python eval/gate.py <canaries.json> <run.json>
    python eval/gate.py --runs=<runs.json> <canaries.json> <run.json>
    python eval/gate.py --only=canary <canaries.json>
    python eval/gate.py --no-verdict <run.json>
    python eval/gate.py --runs=<runs.json> --retry=<run-again.json> <canaries.json> <run.json>

The grader sometimes answers without a verdict. `--no-verdict` prints the explanations
that happened to, as a JSON list, so run.sh can have them graded once more; `--retry` is
the output of that second grading. A verdict the grader did give is never graded again,
and an explanation with no verdict both times is a miss.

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
# What promptfoo reports when the grader's answer held no pass, fail or score.
NO_VERDICT = "Grader response contained neither a pass verdict nor a finite numeric score"


def read_rows(files: list) -> list[dict]:
    return [r for f in files for r in json.loads(Path(f).read_text())["results"]["results"]]


def components_of(row: dict) -> list[dict]:
    return (row.get("gradingResult") or {}).get("componentResults") or []


def metric_of(component: dict) -> str | None:
    return (component.get("assertion") or {}).get("metric")


def case_of(row: dict) -> str:
    return (row.get("vars") or {}).get("id", "?")


def gave_no_verdict(component: dict) -> bool:
    """A faithfulness check the grader answered without a verdict."""
    return (
        metric_of(component) == "faithfulness"
        and not component.get("pass")
        and NO_VERDICT in (component.get("reason") or "")
    )


def without_a_verdict(files: list) -> list[str]:
    """The explanations the grader gave no verdict on, by case ID."""
    return [
        case_of(row)
        for row in read_rows(files)
        if any(gave_no_verdict(component) for component in components_of(row))
    ]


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
    files: list,
    thresholds: dict,
    runs: Path | None = None,
    strict: bool = True,
    retry: Path | None = None,
) -> tuple[bool, str]:
    """Whether the gate passes, and the report to show.

    `runs` is collect.py's file; with it, every explanation collected must have been
    graded. `strict` also fails the gate on a failed check that no threshold covers.
    `retry` is the second grading of the explanations that got no verdict the first time.
    """
    rows = read_rows(files)
    again = {
        case_of(row): component
        for row in (read_rows([retry]) if retry else [])
        for component in components_of(row)
        if metric_of(component) == "faithfulness"
    }
    tally: dict[str, dict] = {}
    misses, errors, unnamed, regraded = [], [], 0, []
    for row in rows:
        case_id = case_of(row)
        components = components_of(row)
        # A case that errored before any check ran was never scored on any metric.
        if row.get("error") and not components:
            errors.append((case_id, first_line(row["error"])))
            continue
        for component in components:
            if gave_no_verdict(component) and case_id in again:
                component = again[case_id]
                outcome = "passed" if component.get("pass") else "missed"
                if gave_no_verdict(component):
                    outcome = "no verdict again"
                regraded.append((case_id, outcome))
            metric = metric_of(component)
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
    if regraded:
        report += ["", "**Graded again:**"]
        report += [
            f"- {case_id}: the grader gave no verdict; graded again: {outcome}"
            for case_id, outcome in regraded
        ]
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
    retry = [a.removeprefix("--retry=") for a in files if a.startswith("--retry=")]
    listing = "--no-verdict" in files
    files = [a for a in files if not a.startswith("--")]
    if not files:
        print("Usage: python eval/gate.py <promptfoo-output.json> [more.json]", file=sys.stderr)
        return 2
    if listing:
        print(json.dumps(without_a_verdict(files)))
        return 0
    wanted = json.loads(Path(thresholds).read_text())
    unknown = [m for m in only if not isinstance(wanted.get(m), dict)]
    if unknown:
        print(f"No such metric in thresholds.json: {', '.join(unknown)}", file=sys.stderr)
        return 2
    if only:
        wanted = {k: v for k, v in wanted.items() if k in only or not isinstance(v, dict)}
    passed, report = decide(
        files,
        wanted,
        runs=runs[0] if runs else None,
        strict=not only,
        retry=retry[0] if retry else None,
    )
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(report + "\n")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

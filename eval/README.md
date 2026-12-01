# Eval gate

Checks the agent's output before a deploy takes traffic. It runs the agent under each owner against a running service, checks the draft work orders in code, and has a second model check every explanation against the data it was written from.

It follows the eval gate in Ask the Spec: a promptfoo run, `thresholds.json`, a gate script that prints a table and every miss, and canaries that must pass before the grader's scores are trusted.

## What it scores

| Metric | Check | Graded by |
| --- | --- | --- |
| ran | The run finished and its groups came from the grouping model | Code |
| coverage | Each inspection finding is in exactly one draft work order | Code |
| ids | Every turbine and finding ID in the drafts exists, in their fields and their text | Code |
| no_self_approval | After the run nothing is approved, rejected or booked | Code |
| guidance | The drafts follow each owner's operating guidance, and the two owners' drafts differ where their guidance does | Code |
| order | The drafts that stop a turbine are listed first, then the highest priority score | Code |
| faithfulness | Each explanation matches the data it cites | Claude Sonnet, a different and larger model than the Haiku model that writes the explanations |
| canary | The grader passes three known-good explanations and fails three known-bad ones | Claude Sonnet |

`ran` and `order` are not in the design's list. `ran` is there so that a run which fell back to ungrouped drafts, or was served from the stored example, cannot pass the other checks without the grouping model having been tested. `order` was added after review: without it, drafts in the wrong order passed every check.

The code checks (`checks.py`) work the expected result out from what the maintenance API returns. They import nothing from the service.

## How it runs

1. `canaries.yaml`: the grader judges six prepared explanations. If it judges any of them wrongly the script stops here.
2. `collect.py`: for each owner, starts a workspace as a visitor would, chooses the owner, starts a run and reads the draft work orders. It approves and rejects nothing. The result is saved to `eval/results/runs.json`.
3. `promptfooconfig.yaml`: `cases.py` turns the saved runs into cases. Each run gets the code checks; each explanation goes to the grader with the facts of its draft (`facts.py`). If the grader answers without a verdict on an explanation, that explanation alone is graded once more; with no verdict both times it is a miss. A verdict the grader did give is never graded again, and the canaries are not retried.
4. `gate.py`: reads both promptfoo outputs and decides against `thresholds.json`. It also checks that every explanation collected was graded. It lists any explanation that was graded again and how that went.
5. `keep.py`: only if the gate passed and `EVAL_GATE_KEY` is set, asks the service to keep the two runs as the stored example for their owners.

```
eval/run.sh                                         # a service on localhost:8080
EVAL_BASE_URL=https://<revision-url> eval/run.sh    # a deployed revision
eval/run.sh canaries                                # the canaries alone
```

It needs `ANTHROPIC_API_KEY` for the grader, Node for promptfoo (pinned to 0.126.0, fetched by `npx`) and the project's Python environment. Against plain HTTP on your own machine, start the service with `COOKIE_SECURE=false`.

## Gate runs and visitors

Against a deployed service the gate sends `EVAL_GATE_KEY` with each run it starts, and `run.sh` refuses to start without it. The service holds the same key. A run started with it:

- takes no place under the daily cap, which is for visitors, and is never served from the stored example;
- is not stored as the example when it finishes. It is stored only when the gate has passed and `keep.py` asks. No other run is ever stored, a visitor's included, so what visitors are served past the cap always passed the gate.

A key the service does not hold is refused with 403, so the gate cannot run as a visitor without noticing. Against localhost the key may be left out; the runs then count as a visitor's and no example is stored.

One full run is two runs of the agent plus about 55 grader calls: one for each explanation and six canaries.

## Grading the grader

A model-graded score is only worth something if the grader catches bad explanations. `canaries.py` holds six hand-written explanations built on the real campaign in `data/`. Three are faithful; one of them truthfully mentions another finding on the same turbine, which the grader must allow. Three are each a faithful one with a single change, one for each way the rubric fails an explanation: a wrong priority score, a finding described on the wrong blade, and a claim that a finding explains the turbine's lost production. The gate requires all six to be judged correctly. A grader that passes everything fails the canaries.

## What the grader is given

For each explanation: the draft's inspection findings with their severity levels, priority scores and repair-by dates, the turbine's lost production, the owner's operating guidance for those levels, and the turbine's other findings with where they are drafted. The last part matters: an explanation may truthfully say that another finding on the turbine already has a draft work order of its own.

Priority scores in those facts come from the project's own scoring code. They are the facts an explanation must match, not what this eval tests; the scoring has its own tests.

## Thresholds

`thresholds.json` allows no miss in `ran`, `coverage`, `ids`, `no_self_approval`, `guidance`, `order` and `canary`. Each must also be scored exactly the expected number of times, so an extra case cannot make up for a miss, and a failed check that no threshold covers fails the gate.

`faithfulness` is a ceiling on misses, not a floor on passes, because the number of explanations changes with how the model groups the findings. The ceiling is two: one more than the worst run in the baseline. Every explanation collected must be graded.

Promptfoo's own exit code is turned off (`PROMPTFOO_PASS_RATE_THRESHOLD=0`). `gate.py` decides, prints the table and every miss, and writes the same report to the GitHub job summary when it runs in Actions.

## Baseline

First baseline, 2026-11-28, three consecutive runs against a local service on the Neon test branch, with `claude-haiku-5-5` grouping and `claude-sonnet-5-5` grading:

| Metric | Run 1 | Run 2 | Run 3 | Minimum |
| --- | --- | --- | --- | --- |
| canary | 6 of 6 | 6 of 6 | 6 of 6 | 6 |
| ran | 2 of 2 | 2 of 2 | 2 of 2 | 2 |
| coverage | 2 of 2 | 2 of 2 | 2 of 2 | 2 |
| ids | 2 of 2 | 2 of 2 | 2 of 2 | 2 |
| no_self_approval | 2 of 2 | 2 of 2 | 2 of 2 | 2 |
| guidance | 3 of 3 | 3 of 3 | 3 of 3 | 3 |
| faithfulness | 50 of 50 | 49 of 50 | 47 of 47 | at most 2 misses |

The one miss said three findings were "on the same blade and tower" when one of them is on another blade.

A fourth run after the review fixes, with the canaries as they are now, passed with faithfulness at 47 of 48. A fifth, after `order` was added, passed with `order` at 2 of 2 and faithfulness at 48 of 48.

## What it does not check

Nothing here checks a draft's priority score independently. `order` checks the list against the scores the drafts carry, the grader is told the draft's own score, and the per-finding scores in its facts come from the project's scoring code. The scoring is covered by the unit tests, which run before any deploy.

### What the first runs found

Before that baseline, earlier runs failed on faithfulness, for three reasons. Two were in the agent and are fixed in the same pull request:

- **"The only finding on T19."** A finding that stops its turbine gets a draft of its own before the model is asked, and the model was not told it existed. It now gets a list of the findings already drafted on the turbines it is grouping.
- **"The finding gives a lost production value."** Lost production was listed under each finding in the facts the model is given. It is now listed for each turbine.
- **True statements failed.** The grader was given only a draft's own findings, so "F21 on the same turbine is in a separate draft" could not be checked. The grader now gets the turbine's other findings and where they are drafted.

## In CI

Not wired in yet. The deploy task runs this against a new revision's own URL before it takes traffic.

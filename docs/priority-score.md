# The priority score

**Status: accepted.** Kiley judged the formula at its pull request on 2026-11-27 and kept it as proposed: standing, not the raw percentage, and no threshold on small lost-production figures for now. The numbers that would change are two constants in `src/work_order_agent/scoring.py`.

The priority score is a number calculated from an inspection finding's severity level and its turbine's lost production. It decides the order in which the maintenance planner sees findings. It is calculated in code. The model is shown scores as facts and never sets or changes one.

The 30 inspection findings scored here are invented for this project. They were not recorded on the real turbines, and they do not cause the measured lost production.

## The formula

```
priority score = severity points + 20 × standing
```

**Severity points** depend only on the severity level:

| Severity level | Severity points |
| --- | --- |
| 1 | 10 |
| 2 | 25 |
| 3 | 40 |
| 4 | 55 |
| 5 | 80 |

**Standing** is where the finding's turbine stands in the farm for lost production, from 0 to 1: the share of the farm's other turbines that lost less than this one. With 21 turbines, the turbine that lost the most stands at 1.00, and a turbine that lost more than 13 of the other 20 stands at 0.65.

A turbine that produced more than its baseline predicted has negative lost production. That counts as zero, so every turbine that lost nothing stands at 0.00 and gets no production points.

The result is rounded to one decimal place and lies between 10 and 100.

## Why this shape

- **Severity level counts most.** A level 5 on a turbine that lost nothing (80) comes before a level 1 on the turbine that lost the most (30).
- **Lost production can move a finding past one severity level, not two.** The steps from level 1 to level 4 are 15 points each and lost production is worth up to 20. So a level 3 on one of the turbines losing the most comes before a level 4 on a turbine losing nothing, but a level 2 never does.
- **Nothing comes before a level 5.** Level 5 means the turbine should stop. The most a level 4 can score is 75, and the least a level 5 can score is 80.
- **Standing, not the raw percentage.** Lost production on this farm runs from −1.52% to 3.02%, and 19 of the 21 turbines are under 1.1%. A formula using the percentage itself would give most turbines few production points (T01, third from the top, would get 7 of the 20), and severity level would set nearly all of the order. Standing spaces the turbines that lost production one place apart, so lost production still changes the order. The seven turbines that lost nothing all stand at 0.00. The comparison is under "The alternative" below.

## Worked examples

Each row is a unit test in `tests/test_scoring.py` with exactly these values.

| Finding | Turbine | Severity level | Lost production (%) | Standing | Calculation | Priority score |
| --- | --- | --- | --- | --- | --- | --- |
| F17 | T19 | 5 | -1.52 | 0.00 | 80 + 20 × 0.00 | 80.0 |
| F13 | T11 | 1 | 3.02 | 1.00 | 10 + 20 × 1.00 | 30.0 |
| F07 | T08 | 3 | 2.09 | 0.95 | 40 + 20 × 0.95 | 59.0 |
| F20 | T16 | 4 | 0.00 | 0.00 | 55 + 20 × 0.00 | 55.0 |
| F11 | T11 | 4 | 3.02 | 1.00 | 55 + 20 × 1.00 | 75.0 |
| F06 | T05 | 5 | -0.01 | 0.00 | 80 + 20 × 0.00 | 80.0 |
| F28 | T12 | 4 | 0.50 | 0.65 | 55 + 20 × 0.65 | 68.0 |
| F29 | T13 | 1 | 0.01 | 0.35 | 10 + 20 × 0.35 | 17.0 |

What they show:

- **F17 and F13** are the two cases the plan asks for. F17 is a severe finding on a turbine that beat its baseline, and it is first in the campaign. F13 is a mild finding on the turbine that lost the most, and it is 23rd of 30.
- **F07 and F20** are the case where lost production changes the order: a level 3 on T08 comes before a level 4 on T16.
- **F11 and F06** show the limit: the highest-scoring level 4 in the campaign is still behind every level 5.
- **F29** shows a weakness. T13 lost 0.01%, which is nothing in practice, but it stands above the seven turbines at zero and gets 7 points for it. See "Limits".

## The whole campaign in priority order

Highest score first. Equal scores are ordered by severity level, highest first, then by finding ID.

| Place | Finding | Turbine | Severity level | Lost production (%) | Standing | Priority score |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | F06 | T05 | 5 | -0.01 | 0.00 | 80.0 |
| 2 | F17 | T19 | 5 | -1.52 | 0.00 | 80.0 |
| 3 | F11 | T11 | 4 | 3.02 | 1.00 | 75.0 |
| 4 | F28 | T12 | 4 | 0.50 | 0.65 | 68.0 |
| 5 | F07 | T08 | 3 | 2.09 | 0.95 | 59.0 |
| 6 | F08 | T08 | 3 | 2.09 | 0.95 | 59.0 |
| 7 | F02 | T01 | 3 | 1.07 | 0.90 | 58.0 |
| 8 | F04 | T03 | 4 | -0.26 | 0.00 | 55.0 |
| 9 | F19 | T21 | 4 | -1.11 | 0.00 | 55.0 |
| 10 | F20 | T16 | 4 | 0.00 | 0.00 | 55.0 |
| 11 | F26 | T09 | 3 | 0.66 | 0.70 | 54.0 |
| 12 | F12 | T11 | 2 | 3.02 | 1.00 | 45.0 |
| 13 | F14 | T11 | 2 | 3.02 | 1.00 | 45.0 |
| 14 | F09 | T08 | 2 | 2.09 | 0.95 | 44.0 |
| 15 | F01 | T01 | 2 | 1.07 | 0.90 | 43.0 |
| 16 | F15 | T14 | 2 | 0.97 | 0.85 | 42.0 |
| 17 | F05 | T03 | 3 | -0.26 | 0.00 | 40.0 |
| 18 | F22 | T02 | 3 | -0.24 | 0.00 | 40.0 |
| 19 | F23 | T04 | 3 | -0.07 | 0.00 | 40.0 |
| 20 | F27 | T10 | 2 | 0.95 | 0.75 | 40.0 |
| 21 | F24 | T06 | 2 | 0.28 | 0.50 | 35.0 |
| 22 | F25 | T07 | 2 | 0.15 | 0.45 | 34.0 |
| 23 | F13 | T11 | 1 | 3.02 | 1.00 | 30.0 |
| 24 | F10 | T08 | 1 | 2.09 | 0.95 | 29.0 |
| 25 | F03 | T01 | 1 | 1.07 | 0.90 | 28.0 |
| 26 | F16 | T14 | 1 | 0.97 | 0.85 | 27.0 |
| 27 | F18 | T19 | 2 | -1.52 | 0.00 | 25.0 |
| 28 | F30 | T20 | 1 | 0.95 | 0.75 | 25.0 |
| 29 | F29 | T13 | 1 | 0.01 | 0.35 | 17.0 |
| 30 | F21 | T16 | 1 | 0.00 | 0.00 | 10.0 |

Tests check both tables above, the points and the comparison table below against the code, so those cannot drift from the formula. The sentences around them are not checked.

## Limits

- **Standing counts places, not size.** The step from 0.97% to 1.07% (T14 to T01) moves a turbine up one place, exactly as far as the step from 2.09% to 3.02% (T08 to T11). Small differences near zero are within the noise of the lost-production method, yet they still earn points (T13, above).
- **The score is relative to this farm.** The same finding on the same turbine would score differently if the other turbines' figures changed. Scores from two farms, or two assessed periods, cannot be compared.
- **Lost production is the turbine's, not the finding's.** Every finding on a turbine gets the same production points. The score makes no claim that a finding causes the lost production.
- **Operating guidance is separate.** The score is the same under both owners. Whether a finding stops the turbine, and its repair-by date, come from the owner's operating guidance in `src/work_order_agent/guidance.py`, applied after scoring.
- **A stop under one owner is not always near the top.** South Owner stops the turbine at level 4 as well as level 5. Three level 3 findings (F07, F08 and F02, at 58 to 59) come before three of those level 4 stops (F04, F19 and F20, at 55). Kiley decided on 2026-11-27 that draft work orders that stop a turbine are listed first, then the rest by priority score. The score itself is unchanged; the list order is applied where drafts are listed.

## The alternative

The simpler formula uses the percentage itself: `severity points + 20 × (lost production ÷ 3%)`, with the percentage held between 0 and 3.

On this campaign the two formulas agree on the first three places and the last. They differ in between. Counting pairs of findings where the one with the lower severity level comes first:

| Formula | Pairs where lost production overrides severity level | Turbines whose findings come before a higher severity level |
| --- | --- | --- |
| Standing (proposed) | 28 | T11, T08, T01, T14 |
| Raw percentage | 11 | T11 |

With the raw percentage, only T11 loses enough to lift a finding past the next severity level: T08, second from the top, would get 13.9 points, under the 15-point step. With standing, the four turbines losing the most can. If severity level should give way less often, lower the 20 production points, or switch to the raw percentage.

## Data credit

Lost-production figures are derived from: Clerc, A., & Lingkan, E. (2026). Hill of Towie wind farm open dataset (Version 2.1.0). Zenodo. https://doi.org/10.5281/zenodo.22662930. Released by RES on behalf of TRIG, CC BY 4.0. Derived figures computed by Kiley Sullivan.

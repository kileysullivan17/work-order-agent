# Where the campaign's findings sit

The 30 inspection findings in `data/campaign.json` are invented for this project. They were not recorded on the real turbines, and they do not cause the measured lost production. Each one is attached to a real turbine from the open Hill of Towie dataset so that a priority score can weigh an inspection finding against that turbine's own production history (see `docs/adr/0001-invented-findings-on-real-open-turbines.md`).

The placement is deliberate. Most of the severe findings sit on turbines that perform as expected, and most of the mild findings sit on the turbines with the most lost production, so the priority score is tested where severity level and lost production disagree.

## The mix

The 21 turbines are split into thirds by lost production (`lost_pct` in `data/turbines.csv`): the seven with the least, the seven in the middle and the seven with the most.

| Third by lost production | Turbines | Findings | Level 4 or 5 | Level 3 | Level 1 or 2 |
| --- | --- | --- | --- | --- | --- |
| Lowest | T19, T21, T03, T02, T04, T05, T16 | 10 | 5 | 3 | 2 |
| Middle | T13, T15, T07, T06, T17, T18, T12 | 4 | 1 | 0 | 3 |
| Highest | T09, T10, T20, T14, T01, T08, T11 | 16 | 1 | 4 | 11 |

Turbines with no finding in this campaign: T15, T17, T18.

## Every finding

Ordered by the turbine's lost production, least first. A negative figure means the turbine produced more than its own baseline predicted.

| Finding | Turbine | Severity level | Lost production (%) | Third | Location |
| --- | --- | --- | --- | --- | --- |
| F17 | T19 | 5 | -1.52 | lowest | blade A, shell, mid-span |
| F18 | T19 | 2 | -1.52 | lowest | blade A, shell, mid-span |
| F19 | T21 | 4 | -1.11 | lowest | blade C, lightning receptor at the tip |
| F04 | T03 | 4 | -0.26 | lowest | blade B, rear edge, mid-span |
| F05 | T03 | 3 | -0.26 | lowest | blade B, rear edge, mid-span |
| F22 | T02 | 3 | -0.24 | lowest | blade A, root collar |
| F23 | T04 | 3 | -0.07 | lowest | nacelle, gearbox housing |
| F06 | T05 | 5 | -0.01 | lowest | blade C, root |
| F20 | T16 | 4 | 0.00 | lowest | blade B, front edge, outer third |
| F21 | T16 | 1 | 0.00 | lowest | tower, ladder cage |
| F29 | T13 | 1 | 0.01 | middle | nacelle, wind sensor mast |
| F25 | T07 | 2 | 0.15 | middle | blade A, water outlet at the tip |
| F24 | T06 | 2 | 0.28 | middle | blade C, front edge, outer third |
| F28 | T12 | 4 | 0.50 | middle | blade B, shell, root end |
| F26 | T09 | 3 | 0.66 | highest | blade B, rear edge, outer third |
| F27 | T10 | 2 | 0.95 | highest | tower, base joint |
| F30 | T20 | 1 | 0.95 | highest | blade A, front edge, tip |
| F15 | T14 | 2 | 0.97 | highest | blade C, rear edge, tip |
| F16 | T14 | 1 | 0.97 | highest | nacelle, cooling vent |
| F01 | T01 | 2 | 1.07 | highest | blade A, front edge, outer third |
| F02 | T01 | 3 | 1.07 | highest | blade A, front edge, tip |
| F03 | T01 | 1 | 1.07 | highest | tower, door frame |
| F07 | T08 | 3 | 2.09 | highest | blade A, front edge, outer third |
| F08 | T08 | 3 | 2.09 | highest | blade B, front edge, outer third |
| F09 | T08 | 2 | 2.09 | highest | blade C, front edge, outer third |
| F10 | T08 | 1 | 2.09 | highest | nacelle, roof hatch |
| F11 | T11 | 4 | 3.02 | highest | blade B, lightning receptor at the tip |
| F12 | T11 | 2 | 3.02 | highest | blade B, shell, outer third |
| F13 | T11 | 1 | 3.02 | highest | blade A, root cover |
| F14 | T11 | 2 | 3.02 | highest | tower, lower flange fasteners |

## Credit

Lost production figures are derived from: Clerc, A., & Lingkan, E. (2026). Hill of Towie wind farm open dataset (Version 2.1.0). Zenodo. https://doi.org/10.5281/zenodo.22662930. Released by RES on behalf of TRIG, CC BY 4.0. Derived figures computed by Kiley Sullivan. The method and its limits are in `data/SOURCE.md`.

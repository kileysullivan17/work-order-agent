# Invented inspection findings, attached to real turbines from open data

Inspection findings are written by Kiley, not taken from any employer or client source, and each one is attached to a real turbine in the open Hill of Towie dataset (CC BY 4.0), so the agent can weigh a finding against that turbine's actual production. A public labeled blade-image dataset was the alternative, but it would have made the project about image classification instead of planning, and it carries no production data to prioritize against.

## Consequences

- Invented findings must not reuse any value from the withheld conversion tables or the employer's damage taxonomy; they are scanned against the pre-redaction vocabulary before publishing, like every other public artifact.
- The turbine make and model stay unnamed, as on the wind upgrade eval page, because the dataset's metadata names a manufacturer on the banned-name list.
- Findings are placed deliberately as a mix: some on turbines that really underperform, and some severe findings on turbines that perform as expected, so the priority score is tested where severity and lost production disagree. The case study says plainly that the findings do not cause the measured shortfall.

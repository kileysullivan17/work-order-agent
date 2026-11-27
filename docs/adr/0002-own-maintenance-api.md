# A small maintenance API built for the project, not an existing maintenance system

The agent talks to a small maintenance API written in Python for this project, holding turbines, inspection findings, draft work orders and approvals. An existing open-source maintenance system run in a container was the alternative. It would look closer to a customer's real stack, but most of the work would go into setup and its data model, and the API design itself is one of the skills the project is meant to show.

## Consequences

- The API is part of the portfolio evidence, so it gets the same treatment as Ask the Spec: documented endpoints, tests, and a container.
- A reviewer may ask how this would connect to a real maintenance system; the case study should answer that directly.

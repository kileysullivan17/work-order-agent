# Grilling session notes, 2026-11-26 (decisions not covered by ADRs)

- Evals: code checks (each finding in exactly one draft work order, the agent never approves, every ID exists) plus a model grader on whether each explanation matches the data, with canaries for the grader, run as a gate on every deploy, as in Ask the Spec.
- Interface: a simple web page listing draft work orders with approve, edit and reject. An MCP server can follow later.
- Scope: version one is a single inspection campaign of about thirty findings, aimed at two weeks. Later campaigns, with findings that repeat and worsen, come after.
- Hosting: one container on Google Cloud Run (web page, API and agent), deployed the way Ask the Spec is, and traced in Langfuse.
- Storage: hosted Postgres on Neon, as in Prize Stats, so approvals persist.
- Public demo: each visitor gets a private copy of the sample data, so one visitor's approvals never reach another.
- Defaults not discussed, open to change: Claude Haiku drafts and explains, Claude Sonnet grades, spend caps at the providers as in Ask the Spec.

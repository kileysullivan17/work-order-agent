# Inspection-to-work-order agent

An agent that turns the inspection findings from one inspection campaign into draft work orders for a maintenance planner. A priority score calculated in code sets the order, each turbine owner's operating guidance is applied as hard rules, and nothing becomes a work order until the planner approves it.

Version one is in progress. The design is in [docs/superpowers/specs](docs/superpowers/specs/2026-11-26-version-one-design.md), the decisions behind it in [docs/adr](docs/adr), and the vocabulary in [CONTEXT.md](CONTEXT.md).

## Run it

Needs [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run pytest
uv run uvicorn work_order_agent.app:app --port 8080
```

Or as a container:

```
docker build -t work-order-agent .
docker run -p 8080:8080 work-order-agent
```

`GET /health` answers `{"ok": true, "version": "..."}`. Settings are read from the environment or a local `.env`; `.env.example` lists them.

## Data

The inspection findings are invented. The turbines and their production history come from an open dataset:

Clerc, A., & Lingkan, E. (2026). Hill of Towie wind farm open dataset (Version 2.1.0) [Dataset]. Zenodo. https://doi.org/10.5281/zenodo.22662930. Released by RES on behalf of TRIG under CC BY 4.0. Derived figures computed by Kiley Sullivan.

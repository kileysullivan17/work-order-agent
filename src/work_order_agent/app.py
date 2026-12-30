"""The web service: one FastAPI app for the page, the maintenance API and the agent."""

from importlib.metadata import version

from fastapi import FastAPI

from .agent.graph import make_model
from .agent.tracing import make_tracer
from .agent_identity import make_agent_identity
from .api import router as api_router
from .api.runs import resume_after_decision
from .db import make_sessions
from .entra import make_entra
from .settings import get_settings
from .web import router as web_router
from .web.sign_in import router as sign_in_router

FROM_SETTINGS = "from settings"


def create_app(database_url: str | None = FROM_SETTINGS) -> FastAPI:
    """Build the service. With no database it still starts; the API answers 503."""
    settings = get_settings()
    if database_url == FROM_SETTINGS:
        database_url = settings.database_url

    app = FastAPI(
        title="Inspection-to-work-order agent",
        summary="Maintenance API and agent that drafts work orders for a planner to approve.",
        version=version("work-order-agent"),
    )
    app.state.database_url = database_url
    app.state.sessions = make_sessions(database_url) if database_url else None
    # The agent. With no API key there is no model, and runs fall back to code alone.
    app.state.grouping_model = make_model(settings)
    app.state.tracer = make_tracer(settings)
    app.state.daily_run_cap = settings.daily_run_cap
    app.state.eval_gate_key = settings.eval_gate_key
    app.state.entra = make_entra(settings)
    app.state.agent_identity = make_agent_identity(settings)
    app.state.checkpoints_ready = False
    # A planner decision saved through the maintenance API resumes the agent's run.
    app.state.on_decision = resume_after_decision

    @app.get("/health", tags=["service"], summary="Check the service")
    def health() -> dict:
        """Report that the service is up, and which version is running."""
        return {"ok": True, "version": app.version}

    app.include_router(api_router)
    app.include_router(web_router)
    app.include_router(sign_in_router)
    return app


app = create_app()

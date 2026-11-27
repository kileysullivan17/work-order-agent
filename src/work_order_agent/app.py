"""The web service: one FastAPI app for the page, the maintenance API and the agent."""

from importlib.metadata import version

from fastapi import FastAPI

from .api import router as api_router
from .db import make_sessions
from .settings import get_settings

FROM_SETTINGS = "from settings"


def create_app(database_url: str | None = FROM_SETTINGS) -> FastAPI:
    """Build the service. With no database it still starts; the API answers 503."""
    if database_url == FROM_SETTINGS:
        database_url = get_settings().database_url

    app = FastAPI(
        title="Inspection-to-work-order agent",
        summary="Maintenance API and agent that drafts work orders for a planner to approve.",
        version=version("work-order-agent"),
    )
    app.state.sessions = make_sessions(database_url) if database_url else None

    @app.get("/health", tags=["service"], summary="Check the service")
    def health() -> dict:
        """Report that the service is up, and which version is running."""
        return {"ok": True, "version": app.version}

    app.include_router(api_router)
    return app


app = create_app()

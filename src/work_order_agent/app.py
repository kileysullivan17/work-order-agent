"""The web service: one FastAPI app for the page, the maintenance API and the agent."""

from importlib.metadata import version

from fastapi import FastAPI


def create_app() -> FastAPI:
    app = FastAPI(
        title="Inspection-to-work-order agent",
        summary="Maintenance API and agent that drafts work orders for a planner to approve.",
        version=version("work-order-agent"),
    )

    @app.get("/health", tags=["service"])
    def health() -> dict:
        """Report that the service is up, and which version is running."""
        return {"ok": True, "version": app.version}

    return app


app = create_app()

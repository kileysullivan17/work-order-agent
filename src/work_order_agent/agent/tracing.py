"""Langfuse tracing of the grouping model's calls.

Off unless both Langfuse keys are set. A trace holds what the model was given (finding IDs,
scores, guidance), the groups it returned and its token usage. It holds nothing about the
visitor: no cookie, no workspace and no run ID ever reaches this module. A tracing failure
is logged and never fails a run.
"""

import asyncio
import logging
from typing import Protocol

from ..settings import Settings

log = logging.getLogger(__name__)


class Tracer(Protocol):
    def record(
        self,
        *,
        attempt: int,
        messages: list,
        groups: list[dict] | None,
        usage: dict,
        errors: list[str],
        owner_id: str,
    ) -> None: ...


class LangfuseTracer:
    def __init__(self, settings: Settings, client=None) -> None:
        self._settings = settings
        self._client = client  # made on first use, so the service starts without Langfuse

    def _langfuse(self):
        if self._client is None:
            from langfuse import Langfuse

            self._client = Langfuse(
                public_key=self._settings.langfuse_public_key,
                secret_key=self._settings.langfuse_secret_key,
                base_url=self._settings.langfuse_base_url,
            )
        return self._client

    def record(self, *, attempt, messages, groups, usage, errors, owner_id) -> None:
        client = self._langfuse()
        generation = client.start_observation(
            name="group_and_explain",
            as_type="generation",
            model=self._settings.grouping_model,
            input=[{"role": role, "content": content} for role, content in messages],
            output={"groups": groups, "errors": errors},
            usage_details={
                "input": usage.get("input_tokens", 0),
                "output": usage.get("output_tokens", 0),
            },
            metadata={"attempt": attempt, "owner_id": owner_id},
            level="WARNING" if errors else "DEFAULT",
        )
        generation.end()
        client.flush()


def make_tracer(settings: Settings) -> Tracer | None:
    """A tracer when both Langfuse keys are set; otherwise tracing is off."""
    if settings.langfuse_public_key and settings.langfuse_secret_key:
        return LangfuseTracer(settings)
    return None


async def trace_safely(tracer: Tracer | None, **record) -> None:
    """Record one model call. Whatever goes wrong here stays here."""
    if tracer is None:
        return
    try:
        # Sending is a network call; keep it off the event loop, and do not wait for long.
        await asyncio.wait_for(asyncio.to_thread(tracer.record, **record), timeout=10)
    except Exception:
        log.warning("Tracing failed; the run carries on", exc_info=True)

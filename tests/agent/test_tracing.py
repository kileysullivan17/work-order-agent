"""Tracing: off unless both Langfuse keys are set, and never able to fail a run."""

import asyncio
from types import SimpleNamespace

from work_order_agent.agent.graph import make_model
from work_order_agent.agent.tracing import LangfuseTracer, make_tracer, trace_safely
from work_order_agent.settings import Settings


def settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


RECORD = {
    "attempt": 1,
    "messages": [("system", "Group the findings."), ("human", "F07 scores 59.0")],
    "groups": [{"finding_ids": ["F07"], "title": "Repair F07", "explanation": "On T08."}],
    "usage": {"input_tokens": 900, "output_tokens": 400},
    "errors": [],
    "owner_id": "owner-north",
}


def test_tracing_is_off_unless_both_keys_are_set():
    assert make_tracer(settings()) is None
    assert make_tracer(settings(langfuse_public_key="pk")) is None
    assert make_tracer(settings(langfuse_secret_key="sk")) is None
    assert make_tracer(settings(langfuse_public_key="", langfuse_secret_key="sk")) is None
    both = make_tracer(settings(langfuse_public_key="pk", langfuse_secret_key="sk"))
    assert isinstance(both, LangfuseTracer)


class FakeLangfuse:
    def __init__(self) -> None:
        self.observations, self.ended, self.flushed = [], 0, 0

    def start_observation(self, **kwargs):
        self.observations.append(kwargs)
        return SimpleNamespace(end=self._end)

    def _end(self) -> None:
        self.ended += 1

    def flush(self) -> None:
        self.flushed += 1


def test_a_model_call_is_recorded_as_one_generation_with_its_token_usage():
    client = FakeLangfuse()
    tracer = LangfuseTracer(settings(grouping_model="the-grouping-model"), client=client)
    tracer.record(**RECORD)

    (seen,) = client.observations
    assert seen["as_type"] == "generation"
    assert seen["model"] == "the-grouping-model"
    assert seen["usage_details"] == {"input": 900, "output": 400}
    assert seen["output"]["groups"] == RECORD["groups"]
    assert seen["input"][1] == {"role": "human", "content": "F07 scores 59.0"}
    assert seen["metadata"] == {"attempt": 1, "owner_id": "owner-north"}
    assert (client.ended, client.flushed) == (1, 1)


def test_a_tracer_that_raises_is_swallowed():
    class Broken:
        def record(self, **record) -> None:
            raise RuntimeError("Langfuse is down")

    asyncio.run(trace_safely(Broken(), **RECORD))
    asyncio.run(trace_safely(None, **RECORD))


def test_there_is_no_grouping_model_without_a_key():
    assert make_model(settings()) is None
    assert make_model(settings(anthropic_api_key="")) is None
    model = make_model(settings(anthropic_api_key="not-a-real-key"))
    assert hasattr(model, "ainvoke")

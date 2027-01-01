"""The grouping model on Bedrock: the call it makes, and how it proves who is calling."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from botocore.stub import Stubber
from pydantic import ValidationError

from work_order_agent.agent import bedrock
from work_order_agent.agent.graph import make_model
from work_order_agent.agent.nodes import Grouping, read_reply
from work_order_agent.settings import Settings

ROLE = "arn:aws:iam::123456789012:role/bedrock"


def settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


@pytest.fixture(autouse=True)
def no_aws_account(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "not-a-real-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "not-a-real-secret")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")


def test_the_provider_is_a_setting_and_anthropic_unless_it_is_set():
    assert settings().model_provider == "anthropic"
    assert make_model(settings()) is None  # no key, no model, as before
    assert hasattr(make_model(settings(model_provider="bedrock")), "ainvoke")
    with pytest.raises(ValidationError):
        settings(model_provider="somewhere-else")


def test_the_model_named_in_a_trace_is_the_one_that_was_called():
    both = {"grouping_model": "direct", "bedrock_model": "on-bedrock"}
    assert settings(**both).model_in_use == "direct"
    assert settings(model_provider="bedrock", **both).model_in_use == "on-bedrock"


GROUPS = {"groups": [{"finding_ids": ["F07"], "title": "Repair F07", "explanation": "On T08."}]}


@pytest.mark.parametrize(
    "model", ["us.anthropic.claude-haiku-5-5", "us.anthropic.claude-haiku-4-5-20251001-v1:0"]
)
def test_an_answer_from_bedrock_reads_like_one_from_anthropic(model):
    config = settings(model_provider="bedrock", bedrock_model=model)
    client = bedrock.make_bedrock_client(config)
    sent = {}
    client.meta.events.register(
        "provide-client-params.bedrock-runtime.Converse", lambda params, **_: sent.update(params)
    )
    answer = {
        "output": {
            "message": {
                "role": "assistant",
                "content": [{"toolUse": {"toolUseId": "t1", "name": "Grouping", "input": GROUPS}}],
            }
        },
        "stopReason": "tool_use",
        "usage": {"inputTokens": 900, "outputTokens": 400, "totalTokens": 1300},
        "metrics": {"latencyMs": 1},
    }
    chat = bedrock.make_bedrock_chat(config, client)
    with Stubber(client) as stub:
        stub.add_response("converse", answer)
        asked = chat.with_structured_output(Grouping, include_raw=True)
        reply = asyncio.run(asked.ainvoke([("system", "Group."), ("human", "F07 scores 59.0")]))

    groups, usage = read_reply(reply)
    assert groups == GROUPS["groups"]
    assert usage == {"input_tokens": 900, "output_tokens": 400}
    assert sent["modelId"] == model
    assert sent["inferenceConfig"]["maxTokens"] == 8000
    # It must answer with the tool, which has no field for a score.
    assert sent["toolConfig"]["toolChoice"] == {"tool": {"name": "Grouping"}}


def test_the_role_is_taken_with_googles_token_and_taken_again_before_it_runs_out(monkeypatch):
    monkeypatch.delenv("AWS_ACCESS_KEY_ID")
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY")
    tokens, calls = iter(["token-1", "token-2"]), []
    lasts = iter([timedelta(minutes=1), timedelta(hours=1)])  # the first is about to expire

    class FakeSts:
        def assume_role_with_web_identity(self, **kwargs):
            calls.append(kwargs)
            number = len(calls)
            return {
                "Credentials": {
                    "AccessKeyId": f"KEY{number}",
                    "SecretAccessKey": "secret",
                    "SessionToken": "session",
                    "Expiration": datetime.now(UTC) + next(lasts),
                },
                "AssumedRoleUser": {"AssumedRoleId": "id", "Arn": ROLE},
            }

    from botocore.session import Session

    create = Session.create_client
    monkeypatch.setattr(
        Session,
        "create_client",
        lambda self, name, *a, **k: FakeSts() if name == "sts" else create(self, name, *a, **k),
    )
    client = bedrock.make_bedrock_client(
        settings(aws_role_arn=ROLE), token_loader=lambda: next(tokens)
    )
    assert calls == []  # the service starts without asking AWS for anything

    credentials = client._request_signer._credentials
    assert credentials.get_frozen_credentials().access_key in ("KEY1", "KEY2")
    assert credentials.get_frozen_credentials().access_key == "KEY2"
    assert [c["WebIdentityToken"] for c in calls] == ["token-1", "token-2"]
    assert {c["RoleArn"] for c in calls} == {ROLE}
    assert {c["RoleSessionName"] for c in calls} == {"work-order-agent"}


def test_google_is_asked_for_a_token_meant_for_this_role_alone():
    def metadata(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "metadata.google.internal"
        assert request.url.params["audience"] == "work-order-agent-bedrock"
        assert request.headers["Metadata-Flavor"] == "Google"
        return httpx.Response(200, text="a-token")

    assert bedrock.google_token(httpx.MockTransport(metadata)) == "a-token"

"""The AWS template agrees with the code it serves, and grants no more than it should."""

from pathlib import Path

import yaml

from work_order_agent.agent.bedrock import AUDIENCE

ROOT = Path(__file__).parents[2]


class Loader(yaml.SafeLoader):
    """Reads CloudFormation's own tags as plain values."""


def _tag(loader, suffix, node):
    return loader.construct_scalar(node)


Loader.add_multi_constructor("!", _tag)
RESOURCES = yaml.load((ROOT / "aws/template.yaml").read_text(), Loader)["Resources"]


def test_only_the_services_own_google_account_may_take_the_role():
    (trust,) = RESOURCES["BedrockRole"]["Properties"]["AssumeRolePolicyDocument"]["Statement"]
    assert trust["Principal"] == {"Federated": "accounts.google.com"}
    assert trust["Condition"]["StringEquals"] == {
        "accounts.google.com:aud": "GoogleServiceAccountId",
        "accounts.google.com:sub": "GoogleServiceAccountId",
        "accounts.google.com:oaud": AUDIENCE,
    }


def test_the_role_can_call_claude_haiku_and_nothing_else():
    (policy,) = RESOURCES["BedrockRole"]["Properties"]["Policies"]
    (allowed,) = policy["PolicyDocument"]["Statement"]
    assert allowed["Action"] == "bedrock:InvokeModel"
    assert all("anthropic.claude-haiku-" in arn for arn in allowed["Resource"])


def test_the_function_named_in_the_template_exists():
    function = RESOURCES["UptimeFunction"]["Properties"]
    module, name = function["Handler"].split(".")
    code = (ROOT / "aws" / function["Code"] / f"{module}.py").read_text()
    assert f"def {name}(" in code

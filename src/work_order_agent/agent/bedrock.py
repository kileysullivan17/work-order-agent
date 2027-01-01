"""The grouping model on Amazon Bedrock, reached without an AWS access key.

On Cloud Run the service asks Google for an identity token and hands it to AWS, whose role
trusts that one service account (`sts:AssumeRoleWithWebIdentity`). AWS answers with keys
that last an hour; botocore asks again before they run out. With no role set, AWS's own
places to look are used instead, so a signed-in AWS CLI works on your own machine.
"""

import httpx
from botocore.config import Config
from botocore.credentials import (
    AssumeRoleWithWebIdentityCredentialFetcher,
    DeferredRefreshableCredentials,
)
from botocore.session import get_session

from ..entra import GOOGLE_IDENTITY
from ..settings import Settings

# The audience asked of Google and required by the role. It must match aws/template.yaml.
AUDIENCE = "work-order-agent-bedrock"
SESSION_NAME = "work-order-agent"


def google_token(transport: httpx.BaseTransport | None = None) -> str:
    """The identity token Google gives this service's own service account."""
    with httpx.Client(transport=transport, timeout=10) as http:
        answer = http.get(
            GOOGLE_IDENTITY,
            params={"audience": AUDIENCE},
            headers={"Metadata-Flavor": "Google"},
        )
        answer.raise_for_status()
        return answer.text


def make_bedrock_client(settings: Settings, token_loader=google_token):
    """A bedrock-runtime client. Making one calls nobody; the first model call does."""
    session = get_session()
    session.set_config_variable("region", settings.aws_region)
    if settings.aws_role_arn:
        fetcher = AssumeRoleWithWebIdentityCredentialFetcher(
            client_creator=session.create_client,
            web_identity_token_loader=token_loader,
            role_arn=settings.aws_role_arn,
            extra_args={"RoleSessionName": SESSION_NAME},
        )
        # Set on the session's own attribute: botocore has no public way to hand it
        # credentials that refresh themselves.
        session._credentials = DeferredRefreshableCredentials(
            refresh_using=fetcher.fetch_credentials, method="assume-role-with-web-identity"
        )
    # The same patience as the direct API: 90 seconds, and one more try.
    config = Config(read_timeout=90, connect_timeout=10, retries={"total_max_attempts": 2})
    return session.create_client("bedrock-runtime", config=config)


def make_bedrock_chat(settings: Settings, client=None):
    from langchain_aws import ChatBedrockConverse

    return ChatBedrockConverse(
        client=client or make_bedrock_client(settings),
        # Only used to look models up; the calls a run makes never touch it.
        bedrock_client=object(),
        model_id=settings.bedrock_model,
        provider="anthropic",
        region_name=settings.aws_region,
        max_tokens=8000,
        # Claude may be told which tool to answer with, whatever its version is called.
        supports_tool_choice_values=("auto", "any", "tool"),
    )

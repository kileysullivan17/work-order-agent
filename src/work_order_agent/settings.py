"""Settings read from the environment, or from a local .env file."""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Every setting is optional here so the service starts, and /health
    # answers, with nothing configured. Features check for what they need.
    database_url: str | None = None
    # A separate Postgres that the test suite empties and rebuilds. Never the one above.
    test_database_url: str | None = None
    # The workspace cookie is sent over HTTPS only. Set to false to try the API over
    # plain HTTP on your own machine.
    cookie_secure: bool = True
    grouping_model: str = "claude-haiku-5-5"
    grader_model: str = "claude-sonnet-5-5"
    # Without a key no model is called: forced drafts are still made, and every other
    # inspection finding gets a draft of its own, flagged ungrouped.
    anthropic_api_key: str | None = None
    # Where the grouping model is called: Anthropic's API, or Claude on Amazon Bedrock.
    model_provider: Literal["anthropic", "bedrock"] = "anthropic"
    # An inference profile ID. A new AWS account may be refused the newest models.
    bedrock_model: str = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
    aws_region: str = "us-east-2"
    # The role the service takes with its Google identity. Unset, AWS's own credentials
    # are looked for, as the AWS CLI does.
    aws_role_arn: str | None = None
    # Tracing is off unless both Langfuse keys are set.
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_base_url: str | None = None
    # Runs that may ask the model in one day (UTC), across every workspace.
    daily_run_cap: int = 50
    # Held by the eval gate alone. A run started with it takes no place under the daily
    # cap, and the gate can have it stored as the example. Unset: no run is a gate run.
    eval_gate_key: str | None = None
    # Microsoft sign-in, on only when the first three are set. The secret is for your own
    # machine; the deployed service proves itself with its Google identity instead.
    entra_tenant_id: str | None = None
    entra_client_id: str | None = None
    entra_redirect_uri: str | None = None
    entra_client_secret: str | None = None
    # The agent's own app registration. Unset, the service issues the agent's tokens itself.
    entra_agent_client_id: str | None = None
    port: int = 8080

    @property
    def model_in_use(self) -> str:
        """The grouping model's ID at the provider that is called."""
        return self.bedrock_model if self.model_provider == "bedrock" else self.grouping_model


@lru_cache
def get_settings() -> Settings:
    return Settings()

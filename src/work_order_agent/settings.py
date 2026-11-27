"""Settings read from the environment, or from a local .env file."""

from functools import lru_cache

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
    port: int = 8080


@lru_cache
def get_settings() -> Settings:
    return Settings()

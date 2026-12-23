"""Settings: secrets and limits come from the environment, interests from a TOML file."""

import tomllib
from pathlib import Path

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    openrouter_api_key: SecretStr | None = None
    model: str = "openai/gpt-6-luna"
    investigator_model: str = "openai/gpt-6-luna"
    fallback_model: str = "anthropic/claude-haiku-5.5"  # used when the main model errors or refuses

    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: int | None = None

    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: str = "https://cloud.langfuse.com"
    langfuse_tracing_environment: str = "development"

    github_token: SecretStr | None = None

    db_path: Path = Path("data/radar.db")
    interests_path: Path = Path("interests.toml")
    interval_minutes: int = Field(default=60, ge=5)
    max_candidates: int = Field(default=25, ge=1)
    min_score: int = Field(default=75, ge=0, le=100)
    max_alerts_per_day: int = Field(default=5, ge=0)
    max_tokens_per_day: int = Field(default=1_000_000, ge=0)


class Interests(BaseModel):
    about_me: str
    topics: list[str]
    ignore: list[str] = []
    github_repos: list[str] = []
    arxiv_query: str = ""
    hn_min_points: int = 100
    max_age_days: int = 3

    @classmethod
    def load(cls, path: Path) -> "Interests":
        return cls.model_validate(tomllib.loads(path.read_text()))

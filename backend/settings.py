"""Application settings, read from the environment and the repo-root env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent
MODELS_CONFIG_PATH = REPO_ROOT / "config" / "models.yaml"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    # Any other spelling is rejected, so a typo cannot pass as development.
    app_env: Literal["development", "production"] = "development"
    auth_enabled: bool = False  # production refuses to start while this is false

    # SecretStr keeps values out of logs and tracebacks.
    groq_api_key: SecretStr = SecretStr("")
    hf_api_token: SecretStr = SecretStr("")
    jwt_secret_key: SecretStr = SecretStr("")
    database_url: SecretStr = SecretStr("")  # may embed a password


@lru_cache
def get_settings() -> Settings:
    return Settings()

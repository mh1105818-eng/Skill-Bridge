"""Application settings, read from environment variables or a .env file."""
import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
# Vercel's filesystem is read-only except /tmp (which is per-instance and wiped on cold start).
ON_VERCEL = bool(os.environ.get("VERCEL"))
_DEFAULT_DB = Path("/tmp/skillbridge.db") if ON_VERCEL else BASE_DIR / "skillbridge.db"


class Settings(BaseSettings):
    # Strip whitespace: values pasted into dashboards or `vercel env add` often carry a trailing newline.
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore", str_strip_whitespace=True)

    app_name: str = "SkillBridge Resume"
    database_url: str = f"sqlite:///{_DEFAULT_DB.as_posix()}"

    # AI provider: mock | gemini | anthropic | openai
    ai_provider: str = "mock"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5-5"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    ai_timeout_seconds: int = 90

    # Upload limits
    max_upload_mb: int = 5
    min_text_chars: int = 200  # below this a PDF is treated as scanned / image-only

    # Failed dealbreakers only warn; they never change the score (plan decision default).
    dealbreakers_cap_score: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()

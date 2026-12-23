"""Application settings loaded from environment (.env supported)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env", override=False)


def _bool_env(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(slots=True)
class Settings:
    root_dir: Path = ROOT_DIR
    app_env: str = "development"
    database_url: str = ""
    session_secret: str = "servicepilot-local-demo-secret-change-in-production"
    cookie_secure: bool = False
    llm_api_key: str | None = None
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = ""
    llm_timeout_seconds: float = 45.0
    llm_max_tokens: int = 2400
    llm_disable_thinking: bool = False
    embedding_dim: int = 384
    retrieval_mode: str = "hybrid"
    max_tool_calls: int = 4
    max_clarify_rounds: int = 2
    rate_limit_per_minute: int = 120

    def __post_init__(self) -> None:
        self.root_dir = Path(self.root_dir)
        if not self.database_url:
            # Production/demo default: real PostgreSQL with pgvector. SQLite is
            # still supported for isolated unit tests via explicit database_url.
            self.database_url = os.getenv(
                "SERVICEPILOT_DB_URL",
                "postgresql+psycopg://postgres@127.0.0.1:5432/servicepilot",
            )
        if self.llm_api_key is not None:
            self.llm_api_key = self.llm_api_key.strip() or None
        self.llm_model = self.llm_model.strip()
        self.llm_base_url = self.llm_base_url.rstrip("/")

    @property
    def llm_mode(self) -> str:
        return "remote" if (self.llm_api_key and self.llm_model) else "local"

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @property
    def model_label(self) -> str:
        if self.llm_mode == "remote":
            return self.llm_model
        return "离线确定性引擎"

    @property
    def data_dir(self) -> Path:
        return self.root_dir / "data"

    @property
    def frontend_dir(self) -> Path:
        return self.root_dir / "frontend"

    @classmethod
    def from_env(cls, **overrides: object) -> "Settings":
        db_url = os.getenv("SERVICEPILOT_DB_URL")
        values: dict[str, object] = {
            "app_env": os.getenv("APP_ENV", "development"),
            "session_secret": os.getenv(
                "SERVICEPILOT_SESSION_SECRET",
                "servicepilot-local-demo-secret-change-in-production",
            ),
            "cookie_secure": _bool_env("SERVICEPILOT_COOKIE_SECURE", False),
            "llm_api_key": os.getenv("SERVICEPILOT_LLM_API_KEY"),
            "llm_base_url": os.getenv(
                "SERVICEPILOT_LLM_BASE_URL", "https://api.openai.com/v1"
            ),
            "llm_model": os.getenv("SERVICEPILOT_LLM_MODEL", ""),
            "llm_timeout_seconds": float(
                os.getenv("SERVICEPILOT_LLM_TIMEOUT_SECONDS", "45")
            ),
            "llm_max_tokens": int(os.getenv("SERVICEPILOT_LLM_MAX_TOKENS", "2400")),
            "llm_disable_thinking": _bool_env("SERVICEPILOT_LLM_DISABLE_THINKING", False),
            "max_tool_calls": int(os.getenv("SERVICEPILOT_MAX_TOOL_CALLS", "4")),
            "retrieval_mode": os.getenv("SERVICEPILOT_RETRIEVAL_MODE", "hybrid"),
            "max_clarify_rounds": int(
                os.getenv("SERVICEPILOT_MAX_CLARIFY_ROUNDS", "2")
            ),
            "rate_limit_per_minute": int(
                os.getenv("SERVICEPILOT_RATE_LIMIT_PER_MINUTE", "120")
            ),
        }
        if db_url:
            values["database_url"] = db_url
        values.update(overrides)
        return cls(**values)  # type: ignore[arg-type]

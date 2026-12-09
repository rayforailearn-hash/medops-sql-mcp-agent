"""Centralized runtime settings loaded from environment / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", "").strip())
    llm_base_url: str = field(
        default_factory=lambda: os.getenv("LLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1").strip()
    )
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "qwen-plus").strip())
    llm_temperature: float = field(default_factory=lambda: float(os.getenv("LLM_TEMPERATURE", "0.0")))

    db_path: Path = field(
        default_factory=lambda: (
            Path(os.getenv("MEDOPS_DB_PATH"))
            if os.getenv("MEDOPS_DB_PATH")
            else PROJECT_ROOT / "data" / "medops.db"
        )
    )

    sql_max_rows: int = field(default_factory=lambda: int(os.getenv("SQL_MAX_ROWS", "200")))
    sql_timeout_seconds: float = field(default_factory=lambda: float(os.getenv("SQL_TIMEOUT_SECONDS", "5.0")))
    max_sql_retries: int = field(default_factory=lambda: int(os.getenv("MAX_SQL_RETRIES", "3")))
    enable_pii_redaction: bool = field(
        default_factory=lambda: os.getenv("ENABLE_PII_REDACTION", "true").lower() in ("1", "true", "yes")
    )

    api_host: str = field(default_factory=lambda: os.getenv("API_HOST", "0.0.0.0"))
    api_port: int = field(default_factory=lambda: int(os.getenv("API_PORT", "8000")))
    cors_origins: list[str] = field(
        default_factory=lambda: [
            o.strip()
            for o in os.getenv("CORS_ORIGINS", "http://localhost:8000,http://localhost:3000").split(",")
            if o.strip()
        ]
    )

    @property
    def is_demo_mode(self) -> bool:
        return not bool(self.llm_api_key)


def get_settings() -> Settings:
    return Settings()

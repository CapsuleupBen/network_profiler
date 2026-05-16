"""Central settings — reads from environment / .env file."""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Server
    server_host: str = "0.0.0.0"
    server_port: int = 8000
    log_level: str = "INFO"

    # OpenAI integration
    use_openai: bool = False
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # Anomaly thresholds (used by analysis pipeline too)
    latency_threshold_ms: float = 500.0
    error_rate_threshold: float = 0.1
    zscore_threshold: float = 3.0
    burst_window_seconds: int = 5
    burst_request_threshold: int = 20


settings = Settings()

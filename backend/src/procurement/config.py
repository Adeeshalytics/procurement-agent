"""Settings read from the environment and the git-ignored .env file.

Secrets are held as SecretStr so they never appear in reprs or logs.
"""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    postgres_user: str = "procurement"
    postgres_password: SecretStr = SecretStr("")
    postgres_db: str = "procurement"
    db_host: str = "localhost"
    db_port: int = 5432
    mcp_db_user: str = "pa_mcp"
    mcp_db_password: SecretStr = SecretStr("")
    api_db_user: str = "pa_api"
    api_db_password: SecretStr = SecretStr("")

    # LLM (used from Stage 2 on). Free tier: keep request rates low.
    gemini_api_key: SecretStr = SecretStr("")
    llm_provider: Literal["gemini", "fake"] = "gemini"
    llm_model: str = "gemini-3.5-flash-lite"
    embedding_model: str = "gemini-embedding-2"
    embedding_dims: int = 768
    llm_requests_per_minute: int = 10
    llm_max_retries: int = 4
    llm_timeout_seconds: float = 90.0
    # List prices for the cost estimate (USD per million tokens; output includes thinking).
    # The free tier is not billed; these give the would-be cost (decision 66).
    llm_input_price_per_mtok: Decimal = Decimal("0.30")
    llm_output_price_per_mtok: Decimal = Decimal("2.50")
    # Agent limits (plan: "Limits and safety")
    agent_max_steps: int = 15
    agent_tool_timeout_seconds: float = 30.0
    agent_tool_retries: int = 2
    agent_compact_results: bool = True  # decision 87: shorter tool results for the model
    llm_cache_enabled: bool = True
    llm_cache_dir: Path = REPO_ROOT / ".cache" / "llm"
    # Minimum cosine similarity for a search result (calibrated on probe queries in Stage 2)
    search_min_similarity: float = 0.65

    # Business settings
    agent_commission_rate: Decimal = Decimal("0.03")
    # Basis for the item's minimum shelf life: "remaining" (strict, default) or "total"
    shelf_life_min_basis: Literal["remaining", "total"] = "remaining"

    # Web app and API (Stage 7)
    session_hours: int = 12
    cookie_secure: bool = False  # set true when the site is served over HTTPS
    # Origins allowed to send state-changing requests (JSON list in .env)
    web_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    # MCP server the API's agent runs use; empty runs the server in-process
    mcp_url: str = ""
    login_max_failures: int = 5  # per username within login_lockout_minutes
    login_lockout_minutes: int = 15
    # Public demo (Stage 9, decisions 89-91)
    demo_visitors: bool = True  # the sign-in page offers read-only "Look around" sessions
    visitor_sessions_per_hour: int = 20  # per client address
    live_runs_per_visitor_per_day: int = 3  # per visitor session or client address, rolling 24 h
    live_runs_per_day: int = 30  # for the whole site, rolling 24 h
    live_run_monthly_cap_usd: Decimal = Decimal("2.00")  # estimated cost of this month's runs
    trusted_proxy_hops: int = 0  # proxies in front of the API that append to X-Forwarded-For

    # Paths
    data_dir: Path = REPO_ROOT / "data"

    def db_url(self, role: Literal["owner", "mcp", "api"] = "owner", database: str | None = None) -> URL:
        user, password = {
            "owner": (self.postgres_user, self.postgres_password),
            "mcp": (self.mcp_db_user, self.mcp_db_password),
            "api": (self.api_db_user, self.api_db_password),
        }[role]
        return URL.create(
            "postgresql+psycopg",
            username=user,
            password=password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=database or self.postgres_db,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()

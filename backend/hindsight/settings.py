"""Single settings module: all configuration from environment variables."""

from __future__ import annotations

import os
import pathlib
from dataclasses import dataclass

from dotenv import load_dotenv

_REPO_ENV = pathlib.Path(__file__).resolve().parents[2] / ".env"
if _REPO_ENV.exists():
    load_dotenv(_REPO_ENV)
else:
    load_dotenv()


def _env(name: str, default: str = "") -> str:
    val = os.environ.get(name)
    return default if val is None else val


def _env_opt(name: str) -> str | None:
    val = os.environ.get(name)
    return val if val else None


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, ValueError, TypeError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError, TypeError):
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.environ.get(name)
    if val is None or val == "":
        return default
    return val.lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    # Time lock
    as_of_date: str | None = None

    # Database & storage
    database_url: str = "sqlite:///data/hindsight.db"
    duckdb_path: str = "data/warehouse.duckdb"
    data_dir: str = "data"
    cache_dir: str = "data/llm_cache"
    umls_data_dir: str = ""

    # Mode
    replay_mode: bool = True

    # Model providers & IDs
    model_provider_triage: str = "anthropic"
    model_id_triage: str = "claude-sonnet-4-20250514"
    model_provider_label: str = "anthropic"
    model_id_label: str = "claude-sonnet-4-20250514"
    model_provider_literature: str = "openai"
    model_id_literature: str = "gpt-4o"
    model_provider_skeptic: str = "anthropic"
    model_id_skeptic: str = "claude-sonnet-4-20250514"
    model_provider_mechanism: str = "openai"
    model_id_mechanism: str = "gpt-4o"
    model_provider_advocate: str = "anthropic"
    model_id_advocate: str = "claude-sonnet-4-20250514"
    model_provider_judge: str = "anthropic"
    model_id_judge: str = "claude-sonnet-4-20250514"
    model_provider_writer: str = "anthropic"
    model_id_writer: str = "claude-sonnet-4-20250514"

    # Stated training cutoffs (YYYY-MM-DD) for leak controls
    cutoff_anthropic: str = "2025-03-31"
    cutoff_openai: str = "2023-10-31"
    cutoff_google: str = "2025-01-31"
    google_api_mode: str = "aistudio"

    # API keys (never commit or log)
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    google_api_key: str = ""
    ncbi_api_key: str = ""
    openfda_api_key: str = ""
    admin_token: str = ""

    # Budgets (per arm, from zero-failure 3-drug B3 pilot: 2,975 tok & $0.001648/dos x 6,120 x 1.5)
    budget_tokens: int = 28_000_000
    budget_cost_usd: float = 16.0
    budget_wall_clock_seconds: int = 3600

    # Protocol
    protocol_frozen_commit: str = ""

    # Deployment
    live_url: str = "http://localhost:8000"
    web_origin: str = "http://localhost:3000"

    # External services
    rxnav_base_url: str = "https://rxnav.nlm.nih.gov/REST"
    dailymed_base_url: str = "https://dailymed.nlm.nih.gov/dailymed/services/v2"
    pubmed_base_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    openfda_base_url: str = "https://api.fda.gov"

    # Concurrency limits per external API
    concurrency_openfda: int = 4
    concurrency_ncbi: int = 4
    concurrency_rxnav: int = 4
    concurrency_dailymed: int = 4
    concurrency_llm: int = 4

    # Alert budget
    alert_budget_k: int = 10

    # Paths
    results_dir: str = "results"
    fixtures_dir: str = "hindsight/tests/fixtures"
    ledger_dir: str = "ledger"

    def model_for_role(self, role: str) -> tuple[str, str, str]:
        """Return (provider, model_id, stated_training_cutoff) for an agent role."""
        r = role.lower()
        provider = getattr(self, f"model_provider_{r}", "anthropic")
        model_id = getattr(self, f"model_id_{r}", "claude-sonnet-4-20250514")
        cutoff = self.cutoff_for_provider(provider)
        return provider, model_id, cutoff

    def cutoff_for_provider(self, provider: str) -> str:
        p = provider.lower()
        if p == "openai":
            return self.cutoff_openai
        if p == "anthropic":
            return self.cutoff_anthropic
        if p in ("google", "gemini", "vertex"):
            return self.cutoff_google
        return "2025-03-31"

    def latest_model_cutoff(self) -> str:
        roles = (
            "triage",
            "label",
            "literature",
            "skeptic",
            "mechanism",
            "advocate",
            "judge",
            "writer",
        )
        cutoffs = [self.model_for_role(r)[2] for r in roles]
        return max(cutoffs) if cutoffs else self.cutoff_anthropic

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            as_of_date=_env_opt("AS_OF_DATE"),
            database_url=_env("DATABASE_URL", cls.database_url),
            duckdb_path=_env("DUCKDB_PATH", cls.duckdb_path),
            data_dir=_env("DATA_DIR", cls.data_dir),
            cache_dir=_env("CACHE_DIR", cls.cache_dir),
            umls_data_dir=_env("UMLS_DATA_DIR", cls.umls_data_dir),
            replay_mode=_env_bool("REPLAY_MODE", True),
            model_provider_triage=_env("MODEL_PROVIDER_TRIAGE", cls.model_provider_triage),
            model_id_triage=_env("MODEL_ID_TRIAGE", cls.model_id_triage),
            model_provider_label=_env("MODEL_PROVIDER_LABEL", cls.model_provider_label),
            model_id_label=_env("MODEL_ID_LABEL", cls.model_id_label),
            model_provider_literature=_env(
                "MODEL_PROVIDER_LITERATURE", cls.model_provider_literature
            ),
            model_id_literature=_env("MODEL_ID_LITERATURE", cls.model_id_literature),
            model_provider_skeptic=_env("MODEL_PROVIDER_SKEPTIC", cls.model_provider_skeptic),
            model_id_skeptic=_env("MODEL_ID_SKEPTIC", cls.model_id_skeptic),
            model_provider_mechanism=_env("MODEL_PROVIDER_MECHANISM", cls.model_provider_mechanism),
            model_id_mechanism=_env("MODEL_ID_MECHANISM", cls.model_id_mechanism),
            model_provider_advocate=_env("MODEL_PROVIDER_ADVOCATE", cls.model_provider_advocate),
            model_id_advocate=_env("MODEL_ID_ADVOCATE", cls.model_id_advocate),
            model_provider_judge=_env("MODEL_PROVIDER_JUDGE", cls.model_provider_judge),
            model_id_judge=_env("MODEL_ID_JUDGE", cls.model_id_judge),
            model_provider_writer=_env("MODEL_PROVIDER_WRITER", cls.model_provider_writer),
            model_id_writer=_env("MODEL_ID_WRITER", cls.model_id_writer),
            cutoff_anthropic=_env("MODEL_CUTOFF_ANTHROPIC", cls.cutoff_anthropic),
            cutoff_openai=_env("MODEL_CUTOFF_OPENAI", cls.cutoff_openai),
            cutoff_google=_env("MODEL_CUTOFF_GOOGLE", cls.cutoff_google),
            google_api_mode=_env("GOOGLE_API_MODE", cls.google_api_mode),
            anthropic_api_key=_env("ANTHROPIC_API_KEY", ""),
            openai_api_key=_env("OPENAI_API_KEY", ""),
            google_api_key=_env("GOOGLE_API_KEY", ""),
            ncbi_api_key=_env("NCBI_API_KEY", ""),
            openfda_api_key=_env("OPENFDA_API_KEY", ""),
            admin_token=_env("ADMIN_TOKEN", ""),
            budget_tokens=_env_int("BUDGET_TOKENS", cls.budget_tokens),
            budget_cost_usd=_env_float("BUDGET_COST_USD", cls.budget_cost_usd),
            budget_wall_clock_seconds=_env_int(
                "BUDGET_WALL_CLOCK_SECONDS", cls.budget_wall_clock_seconds
            ),
            protocol_frozen_commit=_env("PROTOCOL_FROZEN_COMMIT", ""),
            live_url=_env("LIVE_URL", cls.live_url),
            web_origin=_env("WEB_ORIGIN", cls.web_origin),
            concurrency_openfda=_env_int("CONCURRENCY_OPENFDA", cls.concurrency_openfda),
            concurrency_ncbi=_env_int("CONCURRENCY_NCBI", cls.concurrency_ncbi),
            concurrency_rxnav=_env_int("CONCURRENCY_RXNAV", cls.concurrency_rxnav),
            concurrency_dailymed=_env_int("CONCURRENCY_DAILYMED", cls.concurrency_dailymed),
            concurrency_llm=_env_int("CONCURRENCY_LLM", cls.concurrency_llm),
            alert_budget_k=_env_int("ALERT_BUDGET_K", cls.alert_budget_k),
            results_dir=_env("RESULTS_DIR", cls.results_dir),
            fixtures_dir=_env("FIXTURES_DIR", cls.fixtures_dir),
            ledger_dir=_env("LEDGER_DIR", cls.ledger_dir),
        )


settings = Settings.from_env()

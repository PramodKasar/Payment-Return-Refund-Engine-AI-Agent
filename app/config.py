"""Central configuration. All money thresholds are integer centavos (BRL minor units)."""
from __future__ import annotations

import os
import time as _time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

try:  # optional
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent
_PROCESS_START = _time.monotonic()


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


def _env_int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


def _env_rate(name: str, default_bps: int) -> int:
    """Failure rates are kept as basis points (integers) - no floats in the payment path."""
    return int(os.getenv(name, str(default_bps)))


@dataclass
class Settings:
    # LLM
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY", ""))
    anthropic_model: str = field(default_factory=lambda: _env("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
    llm_backend: str = field(default_factory=lambda: _env("LLM_BACKEND", "auto"))  # auto|anthropic|gemini|openai|xai|scripted
    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY", "") or _env("GOOGLE_API_KEY", ""))
    gemini_model: str = field(default_factory=lambda: _env("GEMINI_MODEL", "gemini-3.1-flash-lite"))
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY", ""))
    openai_model: str = field(default_factory=lambda: _env("OPENAI_MODEL", "gpt-4o-mini"))
    xai_api_key: str = field(default_factory=lambda: _env("XAI_API_KEY", ""))
    xai_model: str = field(default_factory=lambda: _env("XAI_MODEL", "grok-4.3"))
    langsmith_api_key: str = field(default_factory=lambda: _env("LANGSMITH_API_KEY", ""))
    langsmith_project: str = field(default_factory=lambda: _env("LANGSMITH_PROJECT", "refund-engine"))
    # Simulation clock
    simulated_today: date = field(default_factory=lambda: date.fromisoformat(_env("SIMULATED_TODAY", "2018-09-15")))
    # Services
    api_url: str = field(default_factory=lambda: _env("API_URL", "http://127.0.0.1:8000"))
    database_url: str = field(
        default_factory=lambda: _env("DATABASE_URL", f"sqlite:///{ROOT / 'data' / 'processed' / 'refund_engine.db'}")
    )
    gateway_secret: str = field(default_factory=lambda: _env("GATEWAY_WEBHOOK_SECRET", "change-me"))
    enable_worker: bool = field(default_factory=lambda: _env("ENABLE_WORKER", "1") == "1")
    # Policy parameters (return_policy.md documents the same values)
    return_window_days: int = 30                      # §1.1
    defect_window_days: int = 90                      # §2.1
    used_refund_bps: int = 5000                       # §2.2  (max 50%)
    restocking_fee_bps: int = 1000                    # §4.3  (10% of item value for used items)
    high_value_minor: int = field(default_factory=lambda: _env_int("HIGH_VALUE_MINOR", 50_000))  # §3.1  R$ 500,00
    velocity_count: int = 3                           # §3.2
    velocity_days: int = 60                           # §3.2
    final_sale_categories: tuple = field(
        default_factory=lambda: tuple(
            c.strip()
            for c in _env(
                "FINAL_SALE_CATEGORIES",
                "flowers,food,drinks,food_drink,la_cuisine,fashion_underwear_and_swimwear",
            ).split(",")
            if c.strip()
        )
    )
    # Guardrails
    max_refund_minor: int = field(default_factory=lambda: _env_int("MAX_REFUND_MINOR", 500_000))  # hard cap R$ 5.000
    max_agent_iterations: int = 8
    max_failed_verifications: int = 3
    max_messages_per_minute: int = 30
    # Payments / worker
    auto_receive: bool = True                         # simulate carrier scan so demo refunds complete
    retry_max_attempts: int = 5
    retry_base_seconds: int = 2
    retry_cap_seconds: int = 300
    gateway_timeout_bps: int = field(default_factory=lambda: _env_rate("GATEWAY_TIMEOUT_BPS", 500))
    gateway_error_bps: int = field(default_factory=lambda: _env_rate("GATEWAY_ERROR_BPS", 500))
    gateway_decline_bps: int = field(default_factory=lambda: _env_rate("GATEWAY_DECLINE_BPS", 200))
    gateway_fail_after_accept_bps: int = field(default_factory=lambda: _env_rate("GATEWAY_FAIL_AFTER_BPS", 300))
    gateway_duplicate_webhook_bps: int = field(default_factory=lambda: _env_rate("GATEWAY_DUP_WEBHOOK_BPS", 1500))
    gateway_reorder_bps: int = field(default_factory=lambda: _env_rate("GATEWAY_REORDER_BPS", 1500))
    # Data
    sample_size: int = field(default_factory=lambda: _env_int("SAMPLE_SIZE", 0))  # 0 = use ALL delivered orders
    data_seed: int = 42

    @property
    def effective_llm_backend(self) -> str:
        """Concrete backend in use: anthropic | gemini | xai | openai | scripted (offline)."""
        if self.llm_backend == "auto":
            for name in ("anthropic", "gemini", "xai", "openai"):
                if self.llm_key(name):
                    return name
            return "scripted"
        return self.llm_backend

    def llm_key(self, backend: str) -> str:
        return {"anthropic": self.anthropic_api_key, "gemini": self.gemini_api_key, "openai": self.openai_api_key, "xai": self.xai_api_key}.get(backend, "")

    @property
    def llm_model(self) -> str:
        return {"anthropic": self.anthropic_model, "gemini": self.gemini_model, "openai": self.openai_model, "xai": self.xai_model}.get(self.effective_llm_backend, "offline-scripted")


settings = Settings()


def now() -> datetime:
    """Simulated clock: SIMULATED_TODAY 12:00 plus real elapsed seconds (monotonic, order preserving)."""
    base = datetime(settings.simulated_today.year, settings.simulated_today.month, settings.simulated_today.day, 12, 0)
    return base + timedelta(seconds=_time.monotonic() - _PROCESS_START)


def today() -> date:
    return settings.simulated_today

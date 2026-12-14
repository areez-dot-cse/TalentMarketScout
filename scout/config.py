"""Settings read once from the environment (.env in development)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _jooble_keys() -> dict[str, str]:
    """Read every JOOBLE_KEY_<CC> variable into {country code: key}. UK is an alias for gb."""
    keys = {}
    for name, value in os.environ.items():
        if name.startswith("JOOBLE_KEY_") and value.strip():
            code = name.removeprefix("JOOBLE_KEY_").lower()
            keys["gb" if code == "uk" else code] = value.strip()
    return keys


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    # LLM: NVIDIA Nemotron 3.5 Super (open weights) on NVIDIA's free endpoint.
    nvidia_api_key: str = field(default_factory=lambda: os.getenv("NVIDIA_API_KEY", ""))
    nvidia_base_url: str = field(
        default_factory=lambda: os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
    )
    nvidia_model: str = field(
        default_factory=lambda: os.getenv("NVIDIA_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")
    )
    structured_method: str = field(default_factory=lambda: os.getenv("STRUCTURED_METHOD", "json_schema"))
    llm_rps: float = field(default_factory=lambda: float(os.getenv("LLM_REQUESTS_PER_SECOND", "0.5")))
    # Low temperature: the agent's calls are extraction and judgment, where steady output matters more than variety.
    llm_temperature: float = field(default_factory=lambda: float(os.getenv("LLM_TEMPERATURE", "0.3")))

    # Jobs data: Jooble issues one free key per country (JOOBLE_KEY_US, JOOBLE_KEY_IN, ...).
    jooble_keys: dict[str, str] = field(default_factory=lambda: _jooble_keys())
    jobs_cache: bool = field(default_factory=lambda: os.getenv("JOBS_CACHE", "0") == "1")

    # Agent tuning
    min_postings: int = field(default_factory=lambda: _int("MIN_POSTINGS", 30))
    max_postings: int = field(default_factory=lambda: _int("MAX_POSTINGS", 250))
    batch_token_budget: int = field(default_factory=lambda: _int("BATCH_TOKEN_BUDGET", 4000))
    max_clarify_rounds: int = field(default_factory=lambda: _int("MAX_CLARIFY_ROUNDS", 3))
    max_fetch_retries: int = 2
    max_api_calls_per_attempt: int = 6

    store_path: str = field(default_factory=lambda: os.getenv("STORE_PATH", "data/scout.db"))


settings = Settings()

# Country code -> local currency, for every market the analytics know how to handle.
COUNTRY_CURRENCY: dict[str, str] = {
    "gb": "GBP", "us": "USD", "at": "EUR", "au": "AUD", "be": "EUR", "br": "BRL",
    "ca": "CAD", "ch": "CHF", "de": "EUR", "es": "EUR", "fr": "EUR", "in": "INR",
    "it": "EUR", "mx": "MXN", "nl": "EUR", "nz": "NZD", "pl": "PLN", "sg": "SGD",
    "za": "ZAR",
}

COUNTRY_NAMES: dict[str, str] = {
    "gb": "United Kingdom", "us": "United States", "at": "Austria", "au": "Australia",
    "be": "Belgium", "br": "Brazil", "ca": "Canada", "ch": "Switzerland", "de": "Germany",
    "es": "Spain", "fr": "France", "in": "India", "it": "Italy", "mx": "Mexico",
    "nl": "Netherlands", "nz": "New Zealand", "pl": "Poland", "sg": "Singapore",
    "za": "South Africa",
}


def job_countries() -> dict[str, str]:
    """Countries this deployment can search: a Jooble key is configured and we know the currency."""
    return {c: COUNTRY_CURRENCY[c] for c in settings.jooble_keys if c in COUNTRY_CURRENCY}

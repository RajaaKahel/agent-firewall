# Agent Firewall — Configuration

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict


@dataclass(frozen=True)
class ProviderPricing:
    """Per-model pricing in USD per 1M tokens. Updated from provider docs."""
    input_price: float
    output_price: float


# Pricing table: (provider, model) -> pricing
# Source: Provider public pricing pages. Version-date on changes.
# Last updated: 2026-06-15
PRICING: Dict[tuple[str, str], ProviderPricing] = {
    # OpenAI
    ("openai", "gpt-4o"): ProviderPricing(input_price=2.50, output_price=10.00),
    ("openai", "gpt-4o-mini"): ProviderPricing(input_price=0.15, output_price=0.60),
    ("openai", "gpt-4o-2024-08-06"): ProviderPricing(input_price=2.50, output_price=10.00),
    ("openai", "gpt-4o-2024-11-20"): ProviderPricing(input_price=2.50, output_price=10.00),
    ("openai", "gpt-4.5-preview"): ProviderPricing(input_price=75.00, output_price=150.00),
    ("openai", "o1"): ProviderPricing(input_price=15.00, output_price=60.00),
    ("openai", "o1-mini"): ProviderPricing(input_price=1.10, output_price=4.40),
    ("openai", "o1-pro"): ProviderPricing(input_price=125.00, output_price=500.00),
    ("openai", "o3-mini"): ProviderPricing(input_price=1.10, output_price=4.40),
    ("openai", "gpt-3.5-turbo"): ProviderPricing(input_price=0.50, output_price=1.50),
    ("openai", "gpt-3.5-turbo-0125"): ProviderPricing(input_price=0.50, output_price=1.50),
    ("openai", "gpt-4-turbo"): ProviderPricing(input_price=10.00, output_price=30.00),
    ("openai", "gpt-4"): ProviderPricing(input_price=30.00, output_price=60.00),
    ("openai", "gpt-4-0125-preview"): ProviderPricing(input_price=10.00, output_price=30.00),
    ("openai", "gpt-4-1106-preview"): ProviderPricing(input_price=10.00, output_price=30.00),
    ("openai", "gpt-4.1"): ProviderPricing(input_price=1.00, output_price=4.00),
    ("openai", "gpt-4.1-mini"): ProviderPricing(input_price=0.40, output_price=1.60),
    ("openai", "gpt-4.1-nano"): ProviderPricing(input_price=0.10, output_price=0.40),
    # Anthropic
    ("anthropic", "claude-sonnet-4-20250514"): ProviderPricing(input_price=3.00, output_price=15.00),
    ("anthropic", "claude-sonnet-4-20250514:beta"): ProviderPricing(input_price=3.00, output_price=15.00),
    ("anthropic", "claude-opus-4-20250514"): ProviderPricing(input_price=15.00, output_price=75.00),
    ("anthropic", "claude-opus-4-20250514:beta"): ProviderPricing(input_price=15.00, output_price=75.00),
    ("anthropic", "claude-3-5-sonnet-20241022"): ProviderPricing(input_price=3.00, output_price=15.00),
    ("anthropic", "claude-3-5-haiku-20241022"): ProviderPricing(input_price=0.80, output_price=4.00),
    ("anthropic", "claude-3-haiku-20240307"): ProviderPricing(input_price=0.25, output_price=1.25),
    ("anthropic", "claude-3-opus-20240229"): ProviderPricing(input_price=15.00, output_price=75.00),
    ("anthropic", "claude-3-5-sonnet-latest"): ProviderPricing(input_price=3.00, output_price=15.00),
    ("anthropic", "claude-sonnet-4-latest"): ProviderPricing(input_price=3.00, output_price=15.00),
    ("anthropic", "claude-opus-4-latest"): ProviderPricing(input_price=15.00, output_price=75.00),
    ("anthropic", "claude-haiku-20240307"): ProviderPricing(input_price=0.25, output_price=1.25),
    # Google
    ("google", "gemini-2.0-pro"): ProviderPricing(input_price=0.00, output_price=0.00),  # Free tier pricing varies
    ("google", "gemini-2.5-pro"): ProviderPricing(input_price=1.25, output_price=5.00),
    ("google", "gemini-2.5-flash"): ProviderPricing(input_price=0.15, output_price=0.60),
    ("google", "gemini-2.0-flash"): ProviderPricing(input_price=0.10, output_price=0.40),
}

# Provider API base URLs
PROVIDER_BASE_URLS: Dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "google": "https://generativelanguage.googleapis.com/v1beta",
}

# Anthropic API version header
ANTHROPIC_API_VERSION = "2023-06-01"


def get_pricing(provider: str, model: str) -> ProviderPricing:
    """Look up pricing for a provider+model combo. Returns zero-pricing if unknown."""
    return PRICING.get((provider, model), ProviderPricing(input_price=0, output_price=0))


def calculate_cost(provider: str, model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Calculate USD cost from token counts. Returns 0.0 if pricing unknown."""
    pricing = get_pricing(provider, model)
    if pricing.input_price == 0 and pricing.output_price == 0:
        return 0.0
    return (
        (prompt_tokens * pricing.input_price / 1_000_000)
        + (completion_tokens * pricing.output_price / 1_000_000)
    )


@dataclass(frozen=True)
class Settings:
    """Application settings from environment variables."""
    host: str = os.getenv("AF_HOST", "0.0.0.0")
    port: int = int(os.getenv("AF_PORT", "8080"))
    db_path: str = os.getenv("AF_DB_PATH", "agent_firewall.db")
    data_dir: str = os.getenv("AF_DATA_DIR", "./data")
    master_key: str = os.getenv("AF_MASTER_KEY", "")
    log_level: str = os.getenv("AF_LOG_LEVEL", "info")
    allowed_origins: list[str] = field(default_factory=list)
    request_timeout: int = int(os.getenv("AF_REQUEST_TIMEOUT", "300"))

    def __post_init__(self):
        # Validate master key exists (needed for encryption)
        if not self.master_key:
            raise ValueError(
                "AF_MASTER_KEY environment variable is required. "
                "Generate one with: python -c 'import secrets; print(secrets.token_hex(32))'"
            )

    @property
    def db_url(self) -> str:
        return f"{self.data_dir}/{self.db_path}"


settings = Settings()


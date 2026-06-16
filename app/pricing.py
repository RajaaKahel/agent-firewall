"""
LLM API pricing table.

Prices are per 1M tokens. Updated 2026-06-16.
Source: OpenAI, Anthropic, and Google Gemini pricing pages.

When providers change prices, update this dict and bump the VERSION.
"""

VERSION = "2026-06-16"

# Format: "model_name": {"input": price_per_1m_tokens, "output": price_per_1m_tokens}
PRICING = {
    # OpenAI models
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "gpt-4o-2024-08-06": {"input": 2.50, "output": 10.00},
    "gpt-4o-2024-11-20": {"input": 2.50, "output": 10.00},
    "gpt-4o-2024-05-13": {"input": 2.50, "output": 10.00},
    "gpt-4-turbo": {"input": 10.00, "output": 30.00},
    "gpt-4-turbo-2024-04-09": {"input": 10.00, "output": 30.00},
    "gpt-4": {"input": 30.00, "output": 60.00},
    "gpt-3.5-turbo": {"input": 0.50, "output": 1.50},
    "gpt-3.5-turbo-0125": {"input": 0.50, "output": 1.50},
    "o1": {"input": 15.00, "output": 60.00},
    "o1-mini": {"input": 1.10, "output": 4.40},
    "o1-preview": {"input": 15.00, "output": 60.00},
    "o3-mini": {"input": 1.10, "output": 4.40},
    "o4-mini": {"input": 1.10, "output": 4.40},
    # Embeddings
    "text-embedding-3-small": {"input": 0.02, "output": 0.02},
    "text-embedding-3-large": {"input": 0.13, "output": 0.13},
    "text-embedding-ada-002": {"input": 0.10, "output": 0.10},

    # Anthropic models
    "claude-sonnet-4-20250514": {"input": 3.00, "output": 15.00},
    "claude-sonnet-4-20250514-thinking-4k": {"input": 3.00, "output": 15.00},
    "claude-sonnet-4-20250514-thinking-8k": {"input": 3.00, "output": 15.00},
    "claude-sonnet-4-20250514-thinking-16k": {"input": 3.00, "output": 15.00},
    "claude-sonnet-4-20250514-thinking-32k": {"input": 3.00, "output": 15.00},
    "claude-3-5-sonnet-20241022": {"input": 3.00, "output": 15.00},
    "claude-3-5-sonnet-latest": {"input": 3.00, "output": 15.00},
    "claude-3-5-haiku-20241022": {"input": 0.80, "output": 4.00},
    "claude-3-5-haiku-latest": {"input": 0.80, "output": 4.00},
    "claude-3-opus-20240229": {"input": 15.00, "output": 75.00},
    "claude-3-opus-latest": {"input": 15.00, "output": 75.00},
    "claude-3-sonnet-20240229": {"input": 3.00, "output": 15.00},
    "claude-3-haiku-20240307": {"input": 0.25, "output": 1.25},

    # Google Gemini models
    "gemini-3-pro": {"input": 1.25, "output": 5.00},
    "gemini-3-pro-preview": {"input": 1.25, "output": 5.00},
    "gemini-2.5-pro": {"input": 1.25, "output": 5.00},
    "gemini-2.5-flash": {"input": 0.15, "output": 0.60},
    "gemini-2.5-flash-lite": {"input": 0.075, "output": 0.30},
    "gemini-2.0-flash": {"input": 0.10, "output": 0.40},
    "gemini-2.0-flash-lite": {"input": 0.075, "output": 0.30},
    "gemini-2.0-flash-thinking": {"input": 0.10, "output": 0.40},
    "gemini-1.5-pro": {"input": 1.25, "output": 5.00},
    "gemini-1.5-flash": {"input": 0.075, "output": 0.30},
    "gemini-1.5-flash-8b": {"input": 0.0375, "output": 0.15},

    # Fallback defaults (if model not in table, use these)
    "_openai_default": {"input": 3.00, "output": 15.00},
    "_anthropic_default": {"input": 3.00, "output": 15.00},
    "_google_default": {"input": 1.25, "output": 5.00},
}


def calculate_cost(model: str, provider: str, prompt_tokens: int, completion_tokens: int) -> float:
    """
    Calculate API cost in USD.

    Args:
        model: The model name (e.g., 'gpt-4o')
        provider: 'openai', 'anthropic', or 'google'
        prompt_tokens: Number of input/prompt tokens
        completion_tokens: Number of output/completion tokens

    Returns:
        Cost in USD
    """
    prices = PRICING.get(model)
    if not prices:
        # Fallback to provider default
        fallback_key = f"_{provider}_default"
        prices = PRICING.get(fallback_key, {"input": 3.00, "output": 15.00})

    cost = (
        (prompt_tokens * prices["input"]) / 1_000_000
        + (completion_tokens * prices["output"]) / 1_000_000
    )
    return round(cost, 8)


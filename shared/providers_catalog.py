from dataclasses import dataclass
from shared.config import get_settings


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    base_url: str
    default_model: str
    fast_model: str
    quality_model: str
    # Cost in USD per 1M tokens (input, output)
    input_usd_per_1m: float
    output_usd_per_1m: float
    # Relative tiers for routing policies (lower is better)
    cost_rank: int
    speed_rank: int
    quality_rank: int


PROVIDER_CATALOG: dict[str, ProviderSpec] = {
    "groq": ProviderSpec(
        name="groq",
        base_url="https://api.groq.com/openai/v1",
        default_model="openai/gpt-oss-20b",
        fast_model="openai/gpt-oss-20b",
        quality_model="openai/gpt-oss-120b",
        input_usd_per_1m=0.05,
        output_usd_per_1m=0.08,
        cost_rank=1,
        speed_rank=1,
        quality_rank=2,
    ),
    "gemini": ProviderSpec(
        name="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        default_model="gemini-3.5-flash-lite",
        fast_model="gemini-3.5-flash-lite",
        quality_model="gemini-pro-latest",
        input_usd_per_1m=0.15,
        output_usd_per_1m=0.60,
        cost_rank=2,
        speed_rank=2,
        quality_rank=1,
    ),
    "openrouter": ProviderSpec(
        name="openrouter",
        base_url="https://openrouter.ai/api/v1",
        default_model="meta-llama/llama-3.1-8b-instruct:free",
        fast_model="meta-llama/llama-3.1-8b-instruct:free",
        quality_model="openai/gpt-4o-mini",
        input_usd_per_1m=0.15,
        output_usd_per_1m=0.60,
        cost_rank=2,
        speed_rank=3,
        quality_rank=2,
    ),
    "openai": ProviderSpec(
        name="openai",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        fast_model="gpt-4o-mini",
        quality_model="gpt-4o",
        input_usd_per_1m=0.15,
        output_usd_per_1m=0.60,
        cost_rank=3,
        speed_rank=2,
        quality_rank=1,
    ),
}


def get_provider_api_key(provider_name: str) -> str:
    s = get_settings()
    mapping = {
        "groq": s.groq_api_key,
        "gemini": s.gemini_api_key,
        "openai": s.openai_api_key,
        "openrouter": s.openrouter_api_key,
    }
    return mapping.get(provider_name, "")


def get_provider_base_url(provider_name: str) -> str:
    s = get_settings()
    mapping = {
        "groq": s.groq_base_url,
        "gemini": s.gemini_base_url,
        "openai": s.openai_base_url,
        "openrouter": s.openrouter_base_url,
    }
    return mapping.get(provider_name) or PROVIDER_CATALOG[provider_name].base_url


def get_enabled_providers() -> list[str]:
    """Return provider names that are active (have API keys, or mock fallback if MOCK_PROVIDERS=true)."""
    s = get_settings()
    enabled = [name for name in PROVIDER_CATALOG if get_provider_api_key(name).strip()]
    if not enabled and s.mock_providers:
        return ["groq", "gemini"]
    if len(enabled) == 1 and s.mock_providers:
        # Ensure at least 2 providers in mock mode
        for name in ["groq", "gemini"]:
            if name not in enabled:
                enabled.append(name)
    return enabled


def calculate_cost_inr(provider_name: str, prompt_tokens: int, completion_tokens: int) -> float:
    s = get_settings()
    spec = PROVIDER_CATALOG.get(provider_name)
    if not spec:
        return 0.0
    usd = (prompt_tokens * spec.input_usd_per_1m + completion_tokens * spec.output_usd_per_1m) / 1_000_000.0
    return round(usd * s.inr_per_usd, 6)

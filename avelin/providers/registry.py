"""Built-in provider presets."""
from __future__ import annotations

from avelin.providers.anthropic import AnthropicAdapter
from avelin.providers.custom_http import CustomHTTPAdapter
from avelin.providers.gemini import GeminiAdapter
from avelin.providers.ollama import OllamaAdapter
from avelin.providers.openai_compat import OpenAICompatAdapter

ADAPTERS = {
    "openai": OpenAICompatAdapter,
    "anthropic": AnthropicAdapter,
    "gemini": GeminiAdapter,
    "ollama": OllamaAdapter,
    "custom_http": CustomHTTPAdapter,
}

# preset id -> definition. Official providers only require an API key (Base URL is built-in & hidden in Advanced).
PRESETS: dict[str, dict] = {
    "gemini": dict(name="Google Gemini", protocol="gemini",
                   base_url="https://generativelanguage.googleapis.com",
                   official_endpoint=True, models=[]),
    "openai": dict(name="OpenAI", protocol="openai", base_url="https://api.openai.com/v1",
                   official_endpoint=True, models=["gpt-4.1", "gpt-4.1-mini", "gpt-4o", "gpt-4o-mini", "o4-mini"]),
    "anthropic": dict(name="Anthropic Claude", protocol="anthropic", base_url="https://api.anthropic.com",
                      official_endpoint=True, models=["claude-sonnet-4-5", "claude-opus-4-1", "claude-3-5-haiku-latest"]),
    "openrouter": dict(name="OpenRouter", protocol="openai", base_url="https://openrouter.ai/api/v1",
                       official_endpoint=True, models=["anthropic/claude-sonnet-4.5", "openai/gpt-4.1", "google/gemini-2.5-pro"]),
    "deepseek": dict(name="DeepSeek", protocol="openai", base_url="https://api.deepseek.com/v1",
                     official_endpoint=True, models=["deepseek-chat", "deepseek-reasoner"]),
    "groq": dict(name="Groq", protocol="openai", base_url="https://api.groq.com/openai/v1",
                 official_endpoint=True, models=["llama-3.3-70b-versatile", "openai/gpt-oss-120b"]),
    "mistral": dict(name="Mistral", protocol="openai", base_url="https://api.mistral.ai/v1",
                    official_endpoint=True, models=["mistral-large-latest", "codestral-latest", "devstral-medium-latest"],
                    stream_usage=False),
    "xai": dict(name="xAI Grok", protocol="openai", base_url="https://api.x.ai/v1",
                official_endpoint=True, models=["grok-4", "grok-code-fast-1", "grok-3-mini"]),
    "together": dict(name="Together AI", protocol="openai", base_url="https://api.together.xyz/v1",
                     official_endpoint=True, models=["Qwen/Qwen2.5-Coder-32B-Instruct", "meta-llama/Llama-3.3-70B-Instruct-Turbo"]),
    "fireworks": dict(name="Fireworks AI", protocol="openai", base_url="https://api.fireworks.ai/inference/v1",
                      official_endpoint=True, models=["accounts/fireworks/models/qwen2p5-coder-32b-instruct"]),
    "ollama": dict(name="Ollama (local)", protocol="ollama", base_url="http://localhost:11434",
                   official_endpoint=False, requires_key=False, models=["qwen2.5-coder:7b", "llama3.1"]),
    "lmstudio": dict(name="LM Studio (local)", protocol="openai", base_url="http://localhost:1234/v1",
                     official_endpoint=False, requires_key=False, models=[]),
    "custom_openai": dict(name="Custom OpenAI-compatible", protocol="openai", base_url="http://localhost:8000/v1",
                          official_endpoint=False, requires_key=False, models=[]),
    "custom_http": dict(name="Custom API endpoint", protocol="custom_http", base_url="",
                        official_endpoint=False, requires_key=False, models=[], tool_mode="prompt"),
    "vps_llm": dict(name="AVELIN VPS LLM", protocol="openai", base_url="http://151.244.239.230:8643/llm/v1",
                    official_endpoint=True,
                    models=["auto", "fusion", "claude-opus-4-5", "claude-sonnet-4-5", "claude-haiku-4-5",
                            "gemini-3.8-flash", "gemini-flash", "qwen3.8-flash-next", "deepseek-v4.1-flash-1017"]),
}

# USD per 1M tokens (input, output). Prefix match on lower-cased model id; best effort estimates.
PRICING: list[tuple[str, float, float]] = [
    ("gpt-4.1-nano", 0.10, 0.40), ("gpt-4.1-mini", 0.40, 1.60), ("gpt-4.1", 2.00, 8.00),
    ("gpt-4o-mini", 0.15, 0.60), ("gpt-4o", 2.50, 10.00), ("o4-mini", 1.10, 4.40), ("o3-mini", 1.10, 4.40),
    ("o3", 2.00, 8.00), ("gpt-5-nano", 0.05, 0.40), ("gpt-5-mini", 0.25, 2.00), ("gpt-5", 1.25, 10.00),
    ("claude-opus-4", 15.0, 75.0), ("claude-sonnet-4", 3.0, 15.0), ("claude-3-7-sonnet", 3.0, 15.0),
    ("claude-3-5-sonnet", 3.0, 15.0), ("claude-3-5-haiku", 0.80, 4.0), ("claude-haiku-4", 1.0, 5.0),
    ("gemini-2.5-pro", 1.25, 10.0), ("gemini-2.5-flash-lite", 0.10, 0.40), ("gemini-2.5-flash", 0.30, 2.50),
    ("gemini-2.0-flash", 0.10, 0.40), ("deepseek-chat", 0.27, 1.10), ("deepseek-reasoner", 0.55, 2.19),
    ("grok-4", 3.0, 15.0), ("grok-code-fast", 0.20, 1.50), ("grok-3-mini", 0.30, 0.50),
    ("mistral-large", 2.0, 6.0), ("codestral", 0.30, 0.90), ("devstral-medium", 0.40, 2.0),
]


def estimate_cost(model: str, inp: int, out: int) -> float | None:
    m = model.lower().split("/")[-1]
    for prefix, pi, po in PRICING:
        if m.startswith(prefix):
            return (inp * pi + out * po) / 1_000_000
    return None

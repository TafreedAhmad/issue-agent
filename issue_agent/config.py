from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field

from dotenv import load_dotenv

DEFAULT_MODELS = {
    "cohere": "command-a-03-2025",
    "anthropic": "claude-haiku-5-5",
    "ollama": "llama3.1:8b",
}

DEFAULT_TEST_COMMAND = "python -m pytest -q -rf -p no:cacheprovider --benchmark-disable"


@dataclass
class Settings:
    provider: str = "cohere"
    model: str = DEFAULT_MODELS["cohere"]
    max_steps: int = 15          # LLM calls allowed per investigation round
    max_review_rounds: int = 2   # extra attempts after a rejected fix
    test_command: list[str] = field(default_factory=lambda: shlex.split(DEFAULT_TEST_COMMAND))
    test_timeout: int = 300      # seconds
    sandbox: str = "auto"        # auto (Docker if running), docker, or local
    sandbox_python: str = "3.12"
    sandbox_extras: str = "tests"  # optional-dependency group installed in the sandbox image


def load_settings() -> Settings:
    load_dotenv()
    os.environ.setdefault("LANGSMITH_PROJECT", "issue-agent")
    provider = os.getenv("AGENT_PROVIDER", "cohere").strip().lower()
    if provider not in DEFAULT_MODELS:
        raise ValueError(f"AGENT_PROVIDER must be one of {sorted(DEFAULT_MODELS)}, got {provider!r}")
    return Settings(
        provider=provider,
        model=os.getenv("AGENT_MODEL") or DEFAULT_MODELS[provider],
        max_steps=int(os.getenv("AGENT_MAX_STEPS", "15")),
        max_review_rounds=int(os.getenv("AGENT_MAX_REVIEW_ROUNDS", "2")),
        test_command=shlex.split(os.getenv("TEST_COMMAND", DEFAULT_TEST_COMMAND)),
        test_timeout=int(os.getenv("TEST_TIMEOUT", "300")),
        sandbox=os.getenv("AGENT_SANDBOX", "auto").strip().lower(),
        sandbox_python=os.getenv("SANDBOX_PYTHON", "3.12"),
        sandbox_extras=os.getenv("SANDBOX_EXTRAS", "tests"),
    )


def get_llm(settings: Settings):
    """Create the chat model for the configured provider."""
    if settings.provider == "cohere":
        from langchain_cohere import ChatCohere
        from langchain_core.rate_limiters import InMemoryRateLimiter

        # Trial keys allow about 20 chat calls a minute
        limiter = InMemoryRateLimiter(requests_per_second=0.3, max_bucket_size=3)
        return ChatCohere(model=settings.model, temperature=0, rate_limiter=limiter)
    if settings.provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(model=settings.model, temperature=0, max_tokens=4096)
    from langchain_ollama import ChatOllama

    return ChatOllama(model=settings.model, temperature=0, num_ctx=16384)
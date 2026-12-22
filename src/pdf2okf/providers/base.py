"""Provider interface and registry.

To add a provider, implement :class:`LLMProvider` and either call :func:`register_provider` or
publish an entry point in the ``pdf2okf.providers`` group. The conversion engine does not change.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from importlib.metadata import entry_points
from typing import Any, Protocol

from ..errors import InputError, ProviderError


class LLMProvider(Protocol):
    name: str
    model: str

    def complete_json(self, system: str, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        """Return an object matching ``schema`` or raise :class:`ProviderError`."""
        ...


ProviderFactory = Callable[[str | None], LLMProvider]
_REGISTRY: dict[str, ProviderFactory] = {}
NO_LLM = "none"


def register_provider(name: str, factory: ProviderFactory) -> None:
    _REGISTRY[name] = factory


def _builtin() -> dict[str, ProviderFactory]:
    from .anthropic_provider import AnthropicProvider
    from .ollama_provider import OllamaProvider
    from .openai_provider import OpenAIProvider

    return {"anthropic": AnthropicProvider, "openai": OpenAIProvider, "ollama": OllamaProvider}


def available_providers() -> list[str]:
    return sorted({NO_LLM, *_builtin(), *_REGISTRY, *(e.name for e in entry_points(group="pdf2okf.providers"))})


def get_provider(name: str, model: str | None = None) -> LLMProvider | None:
    """The provider, or ``None`` for no-LLM mode."""
    if name == NO_LLM:
        return None
    factories = {**_builtin(), **_REGISTRY}
    if name not in factories:
        for entry in entry_points(group="pdf2okf.providers"):
            if entry.name == name:
                factories[name] = entry.load()
    if name not in factories:
        raise InputError(f"Unknown LLM provider {name!r}.", hint=f"Available: {', '.join(available_providers())}.")
    return factories[name](model or os.environ.get("PDF2OKF_LLM_MODEL"))


def require_model(provider: str, model: str | None) -> str:
    if not model:
        raise InputError(
            f"The {provider} provider needs a model name.", hint="Pass --llm-model or set PDF2OKF_LLM_MODEL."
        )
    return model


def parse_object(text: str, provider: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ProviderError(f"{provider} returned invalid JSON.") from exc
    if not isinstance(value, dict):
        raise ProviderError(f"{provider} returned JSON that is not an object.")
    return value

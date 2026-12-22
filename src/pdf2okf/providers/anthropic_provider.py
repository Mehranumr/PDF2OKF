"""Anthropic API through the official SDK (``pip install "pdf2okf[anthropic]"``)."""

from __future__ import annotations

from typing import Any

from ..errors import MissingDependencyError, ProviderError
from .base import parse_object

DEFAULT_MODEL = "claude-opus-5-6"
MAX_TOKENS = 16_000


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, model: str | None = None, client: Any = None) -> None:
        try:
            import anthropic
        except ImportError as exc:
            raise MissingDependencyError("The Anthropic provider", "anthropic") from exc
        self._sdk = anthropic
        self.model = model or DEFAULT_MODEL
        try:
            # The SDK finds credentials itself (ANTHROPIC_API_KEY or an `ant auth login` profile) and retries.
            self._client = client or anthropic.Anthropic()
        except anthropic.AnthropicError as exc:
            raise ProviderError(
                f"No usable Anthropic credentials: {exc}", hint="Set ANTHROPIC_API_KEY.", retryable=False
            ) from exc

    def complete_json(self, system: str, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        sdk = self._sdk
        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={"format": {"type": "json_schema", "schema": schema}},
            )
        except (sdk.AuthenticationError, sdk.PermissionDeniedError) as exc:
            raise ProviderError(
                "Anthropic rejected the credentials.", hint="Check ANTHROPIC_API_KEY.", retryable=False
            ) from exc
        except sdk.NotFoundError as exc:
            raise ProviderError(f"Anthropic does not know the model {self.model!r}.", retryable=False) from exc
        except sdk.BadRequestError as exc:
            raise ProviderError(f"Anthropic rejected the request: {exc}", retryable=False) from exc
        except sdk.RateLimitError as exc:
            raise ProviderError("Anthropic rate limit reached, even after retries.") from exc
        except sdk.APIStatusError as exc:
            raise ProviderError(f"Anthropic returned HTTP {exc.status_code}.") from exc
        except sdk.APIConnectionError as exc:
            raise ProviderError("Anthropic could not be reached.") from exc
        except (sdk.AnthropicError, TypeError) as exc:  # e.g. no credentials found when sending
            raise ProviderError(
                f"The Anthropic request failed: {exc}", hint="Set ANTHROPIC_API_KEY.", retryable=False
            ) from exc
        if response.stop_reason != "end_turn":  # refusal, max_tokens, schema_enforcement_failed
            raise ProviderError(f"Anthropic gave no usable output ({response.stop_reason}).")
        text = next((b.text for b in reversed(response.content) if b.type == "text"), "")
        return parse_object(text, self.name)

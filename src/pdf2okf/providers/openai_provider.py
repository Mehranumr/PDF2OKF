"""OpenAI API through the official SDK (``pip install "pdf2okf[openai]"``).

OPENAI_BASE_URL, read by the SDK, points it at any compatible server.
"""

from __future__ import annotations

from typing import Any

from ..errors import MissingDependencyError, ProviderError
from .base import parse_object, require_model


class OpenAIProvider:
    name = "openai"

    def __init__(self, model: str | None = None, client: Any = None) -> None:
        self.model = require_model(self.name, model)
        try:
            import openai
        except ImportError as exc:
            raise MissingDependencyError("The OpenAI provider", "openai") from exc
        self._sdk = openai
        try:
            self._client = client or openai.OpenAI()
        except openai.OpenAIError as exc:
            raise ProviderError(
                f"No usable OpenAI credentials: {exc}", hint="Set OPENAI_API_KEY.", retryable=False
            ) from exc

    def complete_json(self, system: str, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        sdk = self._sdk
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "extraction", "strict": True, "schema": schema},
                },
            )
        except (sdk.AuthenticationError, sdk.PermissionDeniedError) as exc:
            raise ProviderError(
                "OpenAI rejected the credentials.", hint="Check OPENAI_API_KEY.", retryable=False
            ) from exc
        except (sdk.NotFoundError, sdk.BadRequestError) as exc:
            raise ProviderError(f"OpenAI rejected the request: {exc}", retryable=False) from exc
        except sdk.RateLimitError as exc:
            raise ProviderError("OpenAI rate limit or quota reached.") from exc
        except sdk.APIStatusError as exc:
            raise ProviderError(f"OpenAI returned HTTP {exc.status_code}.") from exc
        except sdk.APIConnectionError as exc:
            raise ProviderError("OpenAI could not be reached.") from exc
        choice = response.choices[0]
        if choice.finish_reason != "stop" or not choice.message.content:
            raise ProviderError(f"OpenAI gave no usable output ({choice.finish_reason}).")
        return parse_object(choice.message.content, self.name)

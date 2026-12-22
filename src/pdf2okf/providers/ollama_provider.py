"""Local models through Ollama's HTTP API. Needs no extra package and sends nothing off the machine."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from ..errors import InputError, ProviderError
from .base import parse_object, require_model

TIMEOUT_SECONDS = 300


def ollama_host() -> str:
    host = os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
    if "://" not in host:
        host = f"http://{host}"
    if urlsplit(host).scheme not in ("http", "https"):
        raise InputError(f"OLLAMA_HOST must be an http or https address, not {host!r}.")
    return host.rstrip("/").replace("//0.0.0.0", "//127.0.0.1")


def ollama_post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    host = ollama_host()
    request = urllib.request.Request(  # noqa: S310 - scheme checked above
        host + path, json.dumps(payload).encode(), {"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            return parse_object(response.read().decode("utf-8", "replace"), "ollama")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        raise ProviderError(
            f"Ollama returned HTTP {exc.code}: {detail}",
            hint="If the model is missing, run: ollama pull <model>",
            retryable=exc.code >= 500,
        ) from exc
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise ProviderError(
            f"Ollama could not be reached at {host}.",
            hint="Start it with: ollama serve",
            retryable=isinstance(exc, TimeoutError),
        ) from exc


class OllamaProvider:
    name = "ollama"

    def __init__(self, model: str | None = None) -> None:
        self.model = require_model(self.name, model)

    def complete_json(self, system: str, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        reply = ollama_post(
            "/api/chat",
            {
                "model": self.model,
                "stream": False,
                "format": schema,
                "options": {"temperature": 0},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            },
        )
        message = reply.get("message")
        if not isinstance(message, dict) or not reply.get("done", True):
            raise ProviderError("Ollama returned an incomplete answer.")
        return parse_object(str(message.get("content", "")), self.name)

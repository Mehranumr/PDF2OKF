"""Settings from the environment. Options passed explicitly always win."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from .errors import InputError

OcrMode = Literal["auto", "off", "force"]
DEFAULT_MAX_FILE_MB = 500
DEFAULT_MAX_PAGES = 10_000


def data_home(env: Mapping[str, str] | None = None) -> Path:
    """Where the search library lives. Nothing is written elsewhere except the packages themselves."""
    value = (env if env is not None else os.environ).get("PDF2OKF_HOME")
    return Path(value).expanduser() if value else Path.home() / ".pdf2okf"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value <= 0:
        raise InputError(f"{name} must be a positive whole number, not {raw!r}.")
    return value


@dataclass(slots=True)
class ConvertOptions:
    engine: str = field(default_factory=lambda: os.environ.get("PDF2OKF_ENGINE") or "pymupdf")
    ocr: OcrMode = "auto"
    ocr_languages: str = field(default_factory=lambda: os.environ.get("PDF2OKF_OCR_LANG") or "eng")
    ocr_dpi: int = 300
    language: str | None = None
    document_type: str | None = None
    password: str | None = field(default_factory=lambda: os.environ.get("PDF2OKF_PASSWORD"), repr=False)
    tokenizer: str = field(default_factory=lambda: os.environ.get("PDF2OKF_TOKENIZER") or "heuristic")
    chunk_tokens: int = 400
    max_chunk_tokens: int = 800
    token_budget: int | None = None
    include_original: bool = True
    optimize: bool = True
    # An LLM is used only when named here. Finding an API key in the environment never enables one.
    llm_provider: str = "none"
    llm_model: str | None = None
    llm_max_chunks: int | None = None
    max_file_mb: int = field(default_factory=lambda: _env_int("PDF2OKF_MAX_FILE_MB", DEFAULT_MAX_FILE_MB))
    max_pages: int = field(default_factory=lambda: _env_int("PDF2OKF_MAX_PAGES", DEFAULT_MAX_PAGES))

    def __post_init__(self) -> None:
        if self.ocr not in ("auto", "off", "force"):
            raise InputError(f"Unknown OCR mode {self.ocr!r}: use auto, off or force.")
        if not 50 <= self.chunk_tokens <= self.max_chunk_tokens:
            raise InputError("Chunk size must be at least 50 tokens and not above the maximum chunk size.")
        if self.token_budget is not None and self.token_budget < 100:
            raise InputError("The token budget must be at least 100.")
        if not 72 <= self.ocr_dpi <= 600:
            raise InputError("OCR resolution must be between 72 and 600 DPI.")

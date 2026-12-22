"""Engine interface and registry. Add an engine by registering a class; nothing else changes."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from ..config import ConvertOptions
from ..errors import InputError
from .ir import ExtractedDocument

Progress = Callable[[int, int], None]


class ExtractionEngine(Protocol):
    name: str

    def extract(self, path: Path, options: ConvertOptions, progress: Progress | None = None) -> ExtractedDocument: ...


def get_engine(name: str) -> ExtractionEngine:
    from .docling_engine import DoclingEngine
    from .pymupdf_engine import PyMuPdfEngine

    engines: dict[str, type[ExtractionEngine]] = {"pymupdf": PyMuPdfEngine, "docling": DoclingEngine}
    if name not in engines:
        raise InputError(f"Unknown extraction engine {name!r}.", hint=f"Available: {', '.join(engines)}.")
    return engines[name]()

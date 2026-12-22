"""Default engine: fast, offline, no models."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pymupdf

from ..config import ConvertOptions
from ..errors import ExtractionError
from ..textutil import squash
from .base import Progress
from .ir import ExtractedDocument
from .layout import build_layout
from .reader import PageReader, check_input, document_warnings, open_pdf

STORE_TRIM_INTERVAL = 25


def read_pages(path: Path, options: ConvertOptions, progress: Progress | None) -> ExtractedDocument:
    """Text, tables and OCR for each page, without layout analysis."""
    check_input(path, options)
    reader = PageReader(options)
    with open_pdf(path, options) as doc:
        document = ExtractedDocument(
            pages=[],
            engine="pymupdf",
            engine_version=str(pymupdf.VersionBind),
            metadata={k: squash(str(v))[:500] for k, v in (doc.metadata or {}).items() if v},
            toc=_read_toc(doc),
            warnings=document_warnings(doc),
        )
        total = doc.page_count
        for index in range(total):
            document.pages.append(reader.read(doc, index))
            if progress:
                progress(index + 1, total)
            if index % STORE_TRIM_INTERVAL == STORE_TRIM_INTERVAL - 1:
                pymupdf.TOOLS.store_shrink(100)  # drop cached page resources
    if reader.ocr_used and reader.ocr:
        document.ocr_engine = reader.ocr.name
    if reader.ocr_problem:
        document.warnings.append(f"OCR was needed but unavailable: {reader.ocr_problem}")
    return document


def _read_toc(doc: Any) -> list[tuple[int, str, int]]:
    try:
        return [(int(level), squash(title), int(page)) for level, title, page in doc.get_toc(simple=True)]
    except Exception:  # a broken outline is not worth failing for
        return []


def check_result(document: ExtractedDocument, name: str) -> None:
    if any(p.blocks for p in document.pages):
        return
    statuses = {p.status for p in document.pages}
    if statuses == {"blank"}:
        raise ExtractionError(f"{name} has no text: every page is blank.")
    detail = "; ".join(document.warnings) or next((p.error for p in document.pages if p.error), "")
    if statuses & {"needs_ocr", "garbled"}:
        raise ExtractionError(
            f"{name} is scanned or has no usable text layer, and OCR produced nothing. {detail}".strip(),
            hint="Install Tesseract and convert again with --ocr auto (check with: pdf2okf doctor).",
        )
    raise ExtractionError(f"No text could be extracted from {name}. {detail}".strip())


class PyMuPdfEngine:
    name = "pymupdf"

    def extract(self, path: Path, options: ConvertOptions, progress: Progress | None = None) -> ExtractedDocument:
        document = read_pages(path, options, progress)
        build_layout(document)
        check_result(document, path.name)
        return document

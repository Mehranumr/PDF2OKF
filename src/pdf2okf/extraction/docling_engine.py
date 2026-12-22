"""Optional engine using Docling's layout models: better with borderless tables and complex pages.

PyMuPDF still decides which pages need OCR and supplies the raw text used to verify quotes, so
page status and evidence mean the same with either engine.
"""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path
from typing import Any

from ..config import ConvertOptions
from ..errors import MissingDependencyError
from ..logs import get_logger
from ..textutil import squash
from .base import Progress
from .ir import Block, ExtractedDocument, TableData
from .layout import (
    HeadingRules,
    _assign_levels,
    _build_page_blocks,
    _find_title,
    finish_blocks,
    heading_number,
    remove_running_lines,
)
from .pymupdf_engine import check_result, read_pages

log = get_logger("docling")
PAGE_BATCH = 20
_PLACEHOLDER_BOX = (0.0, 0.0, 0.0, 0.0)


class DoclingEngine:
    name = "docling"

    def extract(self, path: Path, options: ConvertOptions, progress: Progress | None = None) -> ExtractedDocument:
        try:
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import PdfPipelineOptions
            from docling.document_converter import DocumentConverter, PdfFormatOption
        except ImportError as exc:
            raise MissingDependencyError("The docling engine", "docling") from exc

        document = read_pages(path, options, None)
        document.engine, document.engine_version = "docling", version("docling")
        removed = remove_running_lines(document.pages)
        rules = HeadingRules(document)
        pipeline = PdfPipelineOptions(do_ocr=False, do_table_structure=True)
        converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline)})
        total = len(document.pages)
        for start in range(1, total + 1, PAGE_BATCH):
            batch = document.pages[start - 1 : start - 1 + PAGE_BATCH]
            found: dict[int, list[Block]] = {}
            if any(p.status == "ok" for p in batch):
                try:
                    result = converter.convert(str(path), page_range=(start, start + len(batch) - 1))
                    found = _map_items(result.document)
                except Exception as exc:
                    log.warning("docling failed; using PyMuPDF layout", extra={"first_page": start, "error": str(exc)})
                    document.warnings.append(
                        f"Docling failed on pages {start}-{start + len(batch) - 1}: "
                        f"{type(exc).__name__}. PyMuPDF layout was used there."
                    )
            for page in batch:
                blocks = found.get(page.page) if page.status == "ok" else None
                page.blocks = blocks or _build_page_blocks(page, rules)
            if progress:
                progress(min(start + PAGE_BATCH - 1, total), total)
        document.running_lines += removed
        blocks = finish_blocks(document)
        titles = [b for b in blocks if b.kind == "title"]
        document.title = titles[0].text if titles else _find_title(blocks, document.metadata)
        for extra in titles[1:]:
            extra.kind = "heading"
        _assign_levels(blocks, rules.toc)
        check_result(document, path.name)
        return document


def _map_items(source: Any) -> dict[int, list[Block]]:
    pages: dict[int, list[Block]] = {}
    for item, _ in source.iterate_items():
        if not getattr(item, "prov", None):
            continue
        page = int(item.prov[0].page_no)
        label = str(getattr(item.label, "value", item.label))
        block: Block | None = None
        if label == "table":
            table = _map_table(item)
            block = Block("table", "", page, table=table) if table else None
        else:
            text = squash(getattr(item, "text", "") or "")
            if not text or label in ("page_header", "page_footer"):
                continue
            if label == "title":
                block = Block("title", text, page, size=2.0)
            elif label == "section_header":
                number, _ = heading_number(text)
                block = Block("heading", text, page, number=number, size=1.0)
            elif label == "list_item":
                marker = squash(getattr(item, "marker", "") or "")
                needs_marker = marker and not text.startswith(marker)
                block = Block("list_item", f"{marker} {text}" if needs_marker else text, page)
            elif label == "caption":
                block = Block("caption", text, page)
            elif label == "code":
                block = Block("code", item.text, page)
            else:
                block = Block("paragraph", text, page)
        if block:
            pages.setdefault(page, []).append(block)
    return pages


def _map_table(item: Any) -> TableData | None:
    grid = [[squash(cell.text) for cell in row] for row in item.data.grid]
    if len(grid) < 2 or len(grid[0]) < 2:
        return None
    return TableData(header=grid[0], rows=grid[1:], bbox=_PLACEHOLDER_BOX)

"""Safe access to a PDF with PyMuPDF: opening, page text, tables and OCR rendering."""

from __future__ import annotations

import contextlib
import hashlib
import inspect
import io
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pymupdf
from pymupdf.table import find_tables

from ..config import ConvertOptions
from ..errors import EncryptedPdfError, ExtractionError, InputError, OcrError
from ..logs import get_logger
from ..ocr.tesseract import TesseractOcr
from ..textutil import clean, is_garbled, squash
from .ir import BBox, Line, PageData, TableData

log = get_logger("extraction")
MIN_TEXT_CHARS = 12
MAX_OCR_PIXELS = 40_000_000
# PyMuPDF 2 gates table detection with a neural layout model that takes seconds to load. The ruled-line
# finder does not need it, and leaving it out keeps results the same across PyMuPDF versions.
_TABLE_OPTIONS = {"use_layout": False} if "use_layout" in inspect.signature(find_tables).parameters else {}
_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP
pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)


def check_input(path: Path, options: ConvertOptions) -> None:
    if not path.exists():
        raise InputError(f"File not found: {path}")
    if not path.is_file():
        raise InputError(f"Not a file: {path}")
    size = path.stat().st_size
    if size == 0:
        raise ExtractionError(f"The file is empty: {path}")
    if size > options.max_file_mb * 1024 * 1024:
        raise InputError(
            f"The file is {size / 1048576:.0f} MB; the limit is {options.max_file_mb} MB.",
            hint="Raise it with --max-file-mb or PDF2OKF_MAX_FILE_MB.",
        )
    with path.open("rb") as handle:
        if b"%PDF-" not in handle.read(1024):
            raise InputError(f"Not a PDF (no %PDF header): {path}")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


@contextlib.contextmanager
def open_pdf(path: Path, options: ConvertOptions) -> Iterator[Any]:
    try:
        doc = pymupdf.open(str(path), filetype="pdf")
    except Exception as exc:
        raise ExtractionError(f"The PDF is damaged and could not be opened: {path.name} ({exc})") from exc
    try:
        if doc.needs_pass and not (options.password and doc.authenticate(options.password)):
            raise EncryptedPdfError(
                f"{path.name} is encrypted" + (" and the password is wrong." if options.password else "."),
                hint="Set the PDF2OKF_PASSWORD environment variable to the document password.",
            )
        if doc.page_count == 0:
            raise ExtractionError(f"{path.name} has no readable pages.")
        if doc.page_count > options.max_pages:
            raise InputError(
                f"{path.name} has {doc.page_count} pages; the limit is {options.max_pages}.",
                hint="Raise it with --max-pages or PDF2OKF_MAX_PAGES.",
            )
        yield doc
    finally:
        doc.close()


def document_warnings(doc: Any) -> list[str]:
    """Active content is never run; say that it was there."""
    found: list[str] = []
    if doc.is_repaired:
        found.append("The PDF structure was damaged and had to be repaired; content may be missing.")
    with contextlib.suppress(Exception):
        if doc.embfile_count():
            found.append(f"The PDF has {doc.embfile_count()} embedded file(s). They were ignored.")
    with contextlib.suppress(Exception):
        kind, value = doc.xref_get_key(doc.pdf_catalog(), "OpenAction")
        if kind != "null" and "JavaScript" in value:
            found.append("The PDF contains JavaScript. It was not run.")
    return found


def _page_lines(page: Any) -> list[Line]:
    lines: list[Line] = []
    for group, block in enumerate(page.get_text("dict", flags=_FLAGS)["blocks"]):
        for raw in block.get("lines", ()):
            spans = [s for s in raw["spans"] if s["text"].strip()]
            text = clean("".join(s["text"] for s in raw["spans"])).strip()
            if not spans or not text:
                continue
            main = max(spans, key=lambda s: len(s["text"].strip()))
            chars = sum(len(s["text"].strip()) for s in spans)
            bold = sum(len(s["text"].strip()) for s in spans if s["flags"] & 16 or "bold" in s["font"].lower())
            line = Line(
                text,
                tuple(raw["bbox"]),
                round(main["size"] * 2) / 2,
                bold=bold > chars * 0.9,  # a bold lead-in does not make a heading
                mono=bool(main["flags"] & 8),
                rotated=abs(raw["dir"][1]) > 0.1,
                group=group,
            )
            previous = lines[-1] if lines else None
            # One visual line is often split at wide gaps ("1.   Scope").
            if (
                previous
                and previous.group == group
                and not (previous.rotated or line.rotated)
                and abs(previous.bbox[1] - line.bbox[1]) < line.height * 0.4
                and 0 <= line.bbox[0] - previous.bbox[2] < line.height * 4
            ):
                a, b = previous.bbox, line.bbox
                previous.text += " " + line.text
                previous.bbox = (a[0], min(a[1], b[1]), b[2], max(a[3], b[3]))
                previous.size = max(previous.size, line.size)
                previous.bold = previous.bold and line.bold
            else:
                lines.append(line)
    return lines


def _clean_table(cells: list[list[str | None]], bbox: BBox) -> TableData | None:
    rows = [[squash(c or "") for c in row] for row in cells]
    rows = [r for r in rows if any(r)]
    if len(rows) < 2:
        return None
    keep = [i for i in range(len(rows[0])) if any(r[i] for r in rows)]
    rows = [[r[i] for i in keep] for r in rows]
    filled = sum(1 for r in rows for c in r if c)
    if len(keep) < 2 or filled < 0.3 * len(rows) * len(keep):
        return None
    unnamed = sum(not c for c in rows[0]) > len(keep) / 2
    # Wide tables hold numbers. Many columns of words are the labels of a figure.
    with_digits = sum(1 for r in rows for c in r if any(ch.isdigit() for ch in c))
    wordy = len(keep) > 15 and with_digits < 0.2 * filled
    if wordy or (unnamed and filled < 0.6 * len(rows) * len(keep)):  # a drawing, not a table
        return None
    return TableData(header=rows[0], rows=rows[1:], bbox=bbox)


def _page_tables(page: Any) -> list[TableData]:
    """Ruled tables only: guessing borderless ones from text gaps gives too many false tables."""
    if sum(len(d["items"]) for d in page.get_cdrawings()) < 3:
        return []
    with contextlib.redirect_stdout(io.StringIO()):  # the library prints advertising here
        found = page.find_tables(**_TABLE_OPTIONS)
        return [t for x in found.tables if (t := _clean_table(x.extract(), tuple(x.bbox)))]


def _image_share(page: Any) -> float:
    area = abs(page.rect.width * page.rect.height) or 1.0
    covered = 0.0
    for info in page.get_image_info():
        box = pymupdf.Rect(info["bbox"]) & page.rect
        covered += max(box.width, 0) * max(box.height, 0)
    return min(covered / area, 1.0)


def _render_png(page: Any, dpi: int) -> tuple[bytes, int]:
    area = (page.rect.width / 72) * (page.rect.height / 72)
    if area * dpi * dpi > MAX_OCR_PIXELS:
        dpi = max(int((MAX_OCR_PIXELS / area) ** 0.5), 30)
    return page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False).tobytes("png"), dpi


class PageReader:
    """Reads one page at a time and never keeps page objects or images."""

    def __init__(self, options: ConvertOptions) -> None:
        self.options = options
        self.ocr: TesseractOcr | None = None
        self.ocr_problem: str | None = None
        self.ocr_used = False
        if options.ocr == "force":
            self.ocr = TesseractOcr(options.ocr_languages)

    def _get_ocr(self) -> TesseractOcr | None:
        if self.ocr is None and self.ocr_problem is None and self.options.ocr != "off":
            try:
                self.ocr = TesseractOcr(self.options.ocr_languages)
            except OcrError as exc:
                self.ocr_problem = f"{exc.message} {exc.hint or ''}".strip()
        return self.ocr

    def read(self, doc: Any, index: int) -> PageData:
        number = index + 1
        try:
            page = doc.load_page(index)
            return self._read(page, number)
        except OcrError as exc:
            return PageData(number, "failed", error=f"OCR failed: {exc.message}")
        except Exception as exc:  # one bad page must not lose the others
            log.warning("page could not be read", extra={"page": number, "error": str(exc)})
            return PageData(number, "failed", error=f"{type(exc).__name__}: {exc}"[:300])

    def _read(self, page: Any, number: int) -> PageData:
        data = PageData(number, "ok", width=page.rect.width, height=page.rect.height)
        if page.rotation:
            page.remove_rotation()
        text = clean(page.get_text("text", flags=_FLAGS))
        dense = len(re.sub(r"\s", "", text))
        garbled = is_garbled(text)
        images = _image_share(page) if dense < 100 else 0.0
        scanned = (dense < MIN_TEXT_CHARS and images > 0.05) or (dense < 100 and images > 0.6)
        if self.options.ocr == "force" or garbled or scanned:
            engine = self._get_ocr()
            if engine is not None:
                png, dpi = _render_png(page, self.options.ocr_dpi)
                result = engine.recognize(png, dpi)
                if result.lines:
                    self.ocr_used = True
                    data.status, data.lines, data.raw_text = "ocr", result.lines, result.text
                    data.ocr_confidence = result.confidence
                    return data
                if not dense:  # a picture without writing
                    data.status = "blank"
                    return data
            elif garbled or not dense:
                data.status = "garbled" if garbled else "needs_ocr"
                data.raw_text = "" if garbled else text
                return data
            if garbled:
                data.status = "garbled"
                return data
        if not dense:
            data.status = "blank"
            return data
        data.raw_text = text
        data.lines = _page_lines(page)
        try:
            data.tables = _page_tables(page)
        except Exception as exc:  # table detection is best effort; the text is still there
            log.warning("table detection failed", extra={"page": number, "error": str(exc)})
        return data

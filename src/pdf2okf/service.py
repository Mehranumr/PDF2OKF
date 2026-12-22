"""Operations shared by the CLI, the MCP server and the dashboard."""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from .compiler.package import COMPACT_FILE, FULL_TEXT_FILE, OkfPackage
from .config import ConvertOptions, data_home
from .errors import InputError, Pdf2OkfError
from .extraction.base import Progress
from .logs import get_logger
from .pipeline import convert
from .retrieval.library import Library
from .validation.validator import ValidationReport, validate_package

log = get_logger("service")


def convert_and_index(
    source: Path,
    output: Path | None,
    options: ConvertOptions,
    force: bool = False,
    index: bool = True,
    progress: Progress | None = None,
) -> tuple[OkfPackage, ValidationReport, float]:
    """Convert, validate, add to the library and record the run."""
    started = time.monotonic()
    at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def record(outcome: str, **details: Any) -> None:
        if index:
            try:
                with Library() as library:
                    if "add" in details:
                        library.add(details.pop("add"))
                    library.record(at, str(source.resolve()), outcome, time.monotonic() - started, **details)
            except Pdf2OkfError as exc:  # a broken library must not lose the conversion
                log.warning("the library was not updated", extra={"error": exc.message})

    try:
        result = convert(source, output, options, force=force, progress=progress)
    except Pdf2OkfError as exc:
        record("failed", message=exc.message)
        raise
    report = validate_package(result.package.path)
    record(
        result.manifest.status if report.valid else "invalid",
        add=result.package,
        package=str(result.package.path.resolve()),
        document_id=result.manifest.document_id,
    )
    return result.package, report, time.monotonic() - started


def open_package(reference: str) -> OkfPackage:
    """A bundle folder, or the ID, file name or title of an indexed document."""
    path = Path(reference)
    if path.exists():
        if path.suffix.lower() == ".pdf" and path.with_suffix(".okf").is_dir():
            return OkfPackage(path.with_suffix(".okf"))
        return OkfPackage(path)
    if path.suffix.lower() in (".okf", ".pdf") and path.parent != Path("."):
        raise InputError(f"Not found: {reference}")
    if not (data_home() / "library.db").exists():
        raise InputError(f"Not found: {reference}", hint="Convert a PDF first: pdf2okf convert <file.pdf>")
    with Library() as library:
        return OkfPackage(library.find(reference).package)


def inspect_package(package: OkfPackage) -> dict[str, Any]:
    manifest, index = package.manifest, package.index
    kinds: dict[str, int] = {}
    for fact in package.knowledge.facts:
        kinds[fact.kind] = kinds.get(fact.kind, 0) + 1
    report = package.optimization
    return {
        "package": str(package.path),
        "manifest": manifest.model_dump(mode="json", exclude={"files"}),
        "facts_by_kind": kinds,
        "concepts_by_type": dict(Counter(c.type for c in index.concepts)),
        "running_lines": [r.model_dump() for r in index.running_lines],
        "sections": [
            {
                "id": s.id,
                "file": s.file,
                "title": s.title,
                "level": s.level,
                "pages": [s.page_start, s.page_end],
                "tokens": s.token_count,
            }
            for s in index.sections
        ],
        "tokens": [r.model_dump() for r in report.rows] if report else [],
    }


def read_part(
    package: OkfPackage,
    section: str | None = None,
    page: int | None = None,
    page_to: int | None = None,
    chunk: str | None = None,
    table: str | None = None,
    whole: Literal["full", "compact"] | None = None,
) -> str:
    """The text of a section, page range, chunk or table; the overview when nothing is named."""
    if whole:
        return package.read_text(FULL_TEXT_FILE if whole == "full" else COMPACT_FILE)
    index = package.index
    if section:
        key = section.casefold()
        matches = [s for s in index.sections if s.id == section or (s.number or "").casefold() == key]
        matches = matches or [s for s in index.sections if key in s.title.casefold()]
        if not matches:
            raise InputError(f"No section matches {section!r}.", hint="See the outline with: pdf2okf inspect")
        if len(matches) > 1:
            raise InputError(
                f"{section!r} matches several sections.",
                hint="Use an ID: " + ", ".join(f"{m.id} ({m.title})" for m in matches[:8]),
            )
        return package.read_text(matches[0].file)
    if table:
        for record in index.tables:
            if record.id == table:
                return package.read_text(record.file)
        raise InputError(f"No table has the ID {table!r}.")
    if chunk:
        for item in package.iter_chunks():
            if item.id == chunk:
                return f"{' > '.join(item.section_path)} (p. {item.page_start})\n\n{item.text}\n"
        raise InputError(f"No chunk has the ID {chunk!r}.")
    if page is not None:
        last = page_to if page_to is not None else page
        if not 1 <= page <= last <= package.manifest.page_count:
            raise InputError(f"Pages must be between 1 and {package.manifest.page_count}.")
        raw = package.raw_pages()
        return "\n".join(f"<!-- page {n} -->\n{raw[n].strip()}\n" for n in range(page, last + 1))
    return package.read_text("document.md")


def library_stats() -> dict[str, Any]:
    path = data_home() / "library.db"
    if not path.exists():
        return {"library": str(path), "documents": [], "totals": {"documents": 0}, "history": []}
    with Library() as library:
        notes = library.refresh()
        documents = [asdict(d) for d in library.documents()]
        history = library.history(20)
    measured = [d for d in documents if d["raw_tokens"] and d["compact_tokens"]]
    return {
        "library": str(path),
        "documents": documents,
        "notes": notes,
        "history": history,
        "totals": {
            "documents": len(documents),
            "pages": sum(d["page_count"] for d in documents),
            "facts": sum(d["facts"] for d in documents),
            "raw_tokens": sum(d["raw_tokens"] for d in measured),
            "compact_tokens": sum(d["compact_tokens"] for d in measured),
            "tokenizers": sorted({d["tokenizer"] for d in measured}),
        },
    }

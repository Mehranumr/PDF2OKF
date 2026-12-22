"""Checks a bundle: the Open Knowledge Format rules, then the converter's own promises.

The second part needs the ``.pdf2okf`` folder. Never raises for a bad bundle: it reports.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from ..compiler.package import (
    CHUNKS_FILE,
    DATA,
    ENTITIES_FILE,
    FULL_TEXT_FILE,
    INDEX_FILE,
    KNOWLEDGE_FILE,
    MANIFEST_FILE,
    OPTIMIZATION_FILE,
    RAW_TEXT_FILE,
    RELATIONSHIPS_FILE,
    SOURCE_FILE,
    OkfPackage,
    list_files,
)
from ..errors import PackageError
from ..extraction.reader import sha256_file
from ..intelligence.facts import QuoteChecker
from ..models import Chunk, IndexFile, KnowledgeFile, Manifest
from ..textutil import loose
from .okf import check_bundle

Severity = Literal["error", "warning"]
REQUIRED_FILES = (
    "index.md",
    "document.md",
    FULL_TEXT_FILE,
    KNOWLEDGE_FILE,
    ENTITIES_FILE,
    RELATIONSHIPS_FILE,
    INDEX_FILE,
    CHUNKS_FILE,
    RAW_TEXT_FILE,
)
MAX_PER_CODE = 20


class Issue(BaseModel):
    severity: Severity
    code: str
    message: str
    location: str | None = None


class ValidationReport(BaseModel):
    package: str
    valid: bool
    errors: int
    warnings: int
    checks: list[str]
    issues: list[Issue]


class Validator:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.issues: list[Issue] = []
        self.checks: list[str] = []
        self._counts: Counter[tuple[Severity, str]] = Counter()

    def _add(self, severity: Severity, code: str, message: str, location: str | None = None) -> None:
        self._counts[(severity, code)] += 1
        if self._counts[(severity, code)] <= MAX_PER_CODE:
            self.issues.append(Issue(severity=severity, code=code, message=message, location=location))

    def error(self, code: str, message: str, location: str | None = None) -> None:
        self._add("error", code, message, location)

    def warning(self, code: str, message: str, location: str | None = None) -> None:
        self._add("warning", code, message, location)

    def _load(self, name: str, read: Callable[[], Any]) -> Any:
        try:
            return read()
        except PackageError as exc:
            code = (
                "invalid-json"
                if "not valid JSON" in exc.message
                else "missing-file"
                if "missing from" in exc.message
                else "schema"
            )
            self.error(code, exc.message, name)
            return None

    def run(self) -> ValidationReport:
        self.checks.append("Files follow the Open Knowledge Format 0.3")
        if (self.path / MANIFEST_FILE).is_file() or not (self.path / "index.md").is_file():
            package = OkfPackage(self.path)  # raises only when this is not a bundle at all
            self._okf(own=True)
            self._own(package)
        else:
            self._okf(own=False)
            self.checks.append(f"Not made by pdf2okf (no {DATA} folder), so quotes and pages were not checked")
        for (severity, code), count in self._counts.items():
            if count > MAX_PER_CODE:
                self.issues.append(
                    Issue(severity=severity, code=code, message=f"{count - MAX_PER_CODE} more like this.")
                )
        errors = sum(n for (s, _), n in self._counts.items() if s == "error")
        self.issues.sort(key=lambda i: i.severity != "error")
        return ValidationReport(
            package=str(self.path),
            valid=errors == 0,
            errors=errors,
            warnings=sum(self._counts.values()) - errors,
            checks=self.checks,
            issues=self.issues,
        )

    def _okf(self, own: bool) -> None:
        for finding in check_bundle(self.path):
            # The format tolerates these, but a bundle written by pdf2okf never has them.
            broken = own and finding.code in ("okf-not-a-concept", "okf-version")
            severity: Severity = "error" if broken or finding.severity == "error" else "warning"
            self._add(severity, finding.code, finding.message, finding.file)

    def _own(self, package: OkfPackage) -> None:
        manifest: Manifest | None = self._load(MANIFEST_FILE, lambda: package.manifest)
        knowledge = self._load(KNOWLEDGE_FILE, lambda: package.knowledge)
        entities = self._load(ENTITIES_FILE, lambda: package.entities)
        relationships = self._load(RELATIONSHIPS_FILE, lambda: package.relationships)
        index: IndexFile | None = self._load(INDEX_FILE, lambda: package.index)
        chunks: list[Chunk] | None = self._load(CHUNKS_FILE, lambda: package.chunks)
        self._load(OPTIMIZATION_FILE, lambda: package.optimization)
        raw = self._load(RAW_TEXT_FILE, package.raw_pages)
        self.checks.append("Data files parse and match their schema")

        if manifest:
            self._files(package, manifest)
        if manifest and index:
            self._pages(manifest, index, chunks or [], raw)
        if index:
            self._sections(package, index)
            self._tables(package, index)
        if index and chunks is not None:
            self._chunks(index, chunks)
        if knowledge and index and entities and chunks is not None:
            self._facts(knowledge, index, chunks, {e.id for e in entities.entities}, raw)
        if relationships and index and entities:
            self._relationships(relationships, index, {e.id for e in entities.entities}, raw)
        if manifest:
            self._metadata(manifest, index, knowledge, entities, relationships, chunks)

    # --- individual checks -----------------------------------------------------------------------

    def _files(self, package: OkfPackage, manifest: Manifest) -> None:
        self.checks.append("Required files exist and checksums match")
        present = set(list_files(package.path))
        for name in REQUIRED_FILES:
            if name not in present and name.endswith(".md"):  # missing data files were reported on loading
                self.error("missing-file", f"{name} is missing.", name)
        for name, record in manifest.files.items():
            try:
                target = package.file(name)
            except PackageError as exc:
                self.error("unsafe-path", exc.message, MANIFEST_FILE)
                continue
            if not target.is_file():
                if name not in REQUIRED_FILES:
                    self.error("missing-file", f"{name} is listed in the manifest but missing.", name)
            elif target.stat().st_size != record.size_bytes or sha256_file(target) != record.sha256:
                self.error("checksum", f"{name} was changed after the conversion.", name)
        for name in sorted(present - set(manifest.files) - {MANIFEST_FILE}):
            self.warning("unlisted-file", f"{name} is not listed in the manifest.", name)
        if manifest.source.included:
            if SOURCE_FILE not in manifest.files:
                self.error(
                    "missing-file",
                    "The manifest says the source PDF is included, but it is not listed.",
                    SOURCE_FILE,
                )
            elif manifest.files[SOURCE_FILE].sha256 != manifest.source.sha256:
                self.error("metadata", "The source checksum does not match the PDF in the bundle.", MANIFEST_FILE)

    def _pages(self, manifest: Manifest, index: IndexFile, chunks: list[Chunk], raw: dict[int, str] | None) -> None:
        self.checks.append("Every page is accounted for and has content")
        numbers = Counter(p.page for p in index.pages)
        for page in range(1, manifest.page_count + 1):
            if not numbers[page]:
                self.error("missing-page", f"Page {page} is not in index.json.", f"page {page}")
        for page, count in numbers.items():
            if count > 1 or page > manifest.page_count:
                self.error("missing-page", f"Page {page} is repeated or beyond the page count.", f"page {page}")
        if raw is not None and len(raw) != manifest.page_count:
            self.error(
                "missing-page",
                f"{RAW_TEXT_FILE} has {len(raw)} pages, expected {manifest.page_count}.",
                RAW_TEXT_FILE,
            )
        covered = {n for c in chunks for n in range(c.page_start, c.page_end + 1)}
        messages = {
            "failed": "could not be read",
            "needs_ocr": "is a scan that was not read",
            "garbled": "has unusable text",
        }
        for record in index.pages:
            where = f"page {record.page}"
            if record.status in messages:
                self.warning(
                    "unread-page",
                    f"Page {record.page} {messages[record.status]}" + (f": {record.error}" if record.error else "."),
                    where,
                )
            elif record.status in ("ok", "ocr") and record.page not in covered:
                self.warning("empty-page", f"Page {record.page} was read but added no content.", where)
            if record.ocr_confidence is not None and record.ocr_confidence < 0.7:
                self.warning(
                    "low-ocr-confidence",
                    f"Page {record.page} has OCR confidence {record.ocr_confidence:.2f}.",
                    where,
                )
        if not chunks:
            self.error("empty-extraction", "The bundle has no content.")

    def _sections(self, package: OkfPackage, index: IndexFile) -> None:
        self.checks.append("Sections are complete and linked")
        identifiers = {s.id for s in index.sections}
        if len(identifiers) != len(index.sections):
            self.error("duplicate-id", "Section IDs are not unique.", INDEX_FILE)
        if not index.sections:
            self.error("missing-section", "There are no sections.", INDEX_FILE)
        for section in index.sections:
            if not self._exists(package, section.file):
                self.error("missing-section", f"The file of {section.id} is missing: {section.file}", section.id)
            if section.parent_id and section.parent_id not in identifiers:
                self.error("broken-reference", f"{section.id} has an unknown parent {section.parent_id}.", section.id)
        siblings: dict[tuple[str | None, str], list[int]] = {}
        for section in index.sections:
            if section.number and re.fullmatch(r"\d+(\.\d+)*", section.number):
                prefix, _, last = section.number.rpartition(".")
                siblings.setdefault((section.parent_id, prefix), []).append(int(last))
        for (_, prefix), values in siblings.items():
            gaps = sorted(set(range(min(values), max(values))) - set(values))
            if len(values) > 2 and gaps and len(gaps) <= len(values):
                shown = ", ".join(f"{prefix}.{g}" if prefix else str(g) for g in gaps[:5])
                self.warning("missing-section", f"Section numbering skips {shown}; a heading may have been missed.")

    def _exists(self, package: OkfPackage, relative: str) -> bool:
        try:
            return package.file(relative).is_file()
        except PackageError as exc:
            self.error("unsafe-path", exc.message)
            return True

    def _tables(self, package: OkfPackage, index: IndexFile) -> None:
        self.checks.append("Tables are readable and plausible")
        for record in index.tables:
            data = self._load(record.data_file, partial(package.table, record.data_file))
            if not self._exists(package, record.file):
                self.error("missing-file", f"{record.file} is missing.", record.id)
            if data is None:
                continue
            if len(data.rows) != record.rows or len(data.header) != record.columns:
                self.error("metadata", f"{record.id} has a different size than index.json says.", record.id)
            if record.empty_cell_ratio > 0.5:
                self.warning(
                    "table-quality",
                    f"{record.id} on page {record.page} is {record.empty_cell_ratio:.0%} empty; "
                    "it may be merged cells or not a table.",
                    record.id,
                )
            if sum(bool(h) for h in data.header) < len(data.header) / 2:
                self.warning(
                    "table-quality",
                    f"{record.id} on page {record.page} has mostly unnamed columns.",
                    record.id,
                )

    def _chunks(self, index: IndexFile, chunks: list[Chunk]) -> None:
        self.checks.append("Chunks link to sections and pages")
        sections = {s.id: s for s in index.sections}
        identifiers = {c.id for c in chunks}
        pages = {p.page for p in index.pages}
        if len(identifiers) != len(chunks):
            self.error("duplicate-id", "Chunk IDs are not unique.", CHUNKS_FILE)
        for chunk in chunks:
            section = sections.get(chunk.section_id)
            if section is None:
                self.error("broken-reference", f"{chunk.id} names an unknown section {chunk.section_id}.", chunk.id)
            elif not (section.page_start <= chunk.page_start and chunk.page_end <= section.page_end):
                self.error("metadata", f"{chunk.id} lies outside the pages of {section.id}.", chunk.id)
            if chunk.page_start not in pages or chunk.page_end not in pages:
                self.error("broken-reference", f"{chunk.id} names a page that does not exist.", chunk.id)
            if chunk.duplicate_of and chunk.duplicate_of not in identifiers:
                self.error("broken-reference", f"{chunk.id} duplicates an unknown chunk.", chunk.id)
        for record in index.sections:
            for identifier in set(record.chunk_ids) - identifiers:
                self.error("broken-reference", f"{record.id} lists an unknown chunk {identifier}.", record.id)

    def _facts(
        self,
        knowledge: KnowledgeFile,
        index: IndexFile,
        chunks: list[Chunk],
        entity_ids: set[str],
        raw: dict[int, str] | None,
    ) -> None:
        self.checks.append("Every fact quotes its source page")
        sections, chunk_ids = {s.id for s in index.sections}, {c.id for c in chunks}
        checker = QuoteChecker(raw or {})
        seen: dict[str, str] = {}
        identifiers: set[str] = set()
        for fact in knowledge.facts:
            if fact.id in identifiers:
                self.error("duplicate-id", f"{fact.id} is used twice.", fact.id)
            identifiers.add(fact.id)
            key = loose(fact.statement)
            if key in seen:
                self.warning("duplicate-fact", f"{fact.id} repeats {seen[key]}.", fact.id)
            seen.setdefault(key, fact.id)
            for name, value, known in (
                ("section", fact.section_id, sections),
                ("chunk", fact.chunk_id, chunk_ids),
            ):
                if value not in known:
                    self.error("broken-reference", f"{fact.id} names an unknown {name} {value}.", fact.id)
            for identifier in set(fact.entity_ids) - entity_ids:
                self.error("broken-reference", f"{fact.id} names an unknown entity {identifier}.", fact.id)
            if raw is not None:
                for item in fact.evidence:
                    if not checker.holds(item.page, item.quote, fact.kind == "table_row"):
                        self.error("missing-citation", f"The quote of {fact.id} is not on page {item.page}.", fact.id)

    def _relationships(
        self, relationships: Any, index: IndexFile, entity_ids: set[str], raw: dict[int, str] | None
    ) -> None:
        self.checks.append("Relationships resolve")
        known = entity_ids | {s.id for s in index.sections} | {t.id for t in index.tables}
        checker = QuoteChecker(raw or {})
        unresolved = 0
        for item in relationships.relationships:
            for identifier in (item.source_id, item.target_id):
                if identifier is not None and identifier not in known:
                    self.error("broken-reference", f"{item.id} names an unknown object {identifier}.", item.id)
            if raw is not None and not checker.holds(item.evidence.page, item.evidence.quote):
                self.error(
                    "missing-citation",
                    f"The quote of {item.id} is not on page {item.evidence.page}.",
                    item.id,
                )
            unresolved += item.target_id is None and " of the " not in item.target_text
        if unresolved:
            self.warning(
                "unresolved-reference",
                f"{unresolved} cross-reference(s) in the document point to something that was not found in it.",
                RELATIONSHIPS_FILE,
            )

    def _metadata(
        self,
        manifest: Manifest,
        index: Any,
        knowledge: Any,
        entities: Any,
        relationships: Any,
        chunks: list[Chunk] | None,
    ) -> None:
        self.checks.append("Manifest metadata agrees with the content")
        actual = {
            "sections": len(index.sections) if index else None,
            "tables": len(index.tables) if index else None,
            "facts": len(knowledge.facts) if knowledge else None,
            "entities": len(entities.entities) if entities else None,
            "relationships": len(relationships.relationships) if relationships else None,
            "chunks": len(chunks) if chunks is not None else None,
            "concepts": len(index.concepts) if index else None,
        }
        for name, count in actual.items():
            stated = getattr(manifest.counts, name)
            if count is not None and count != stated:
                self.error(
                    "metadata",
                    f"The manifest states {stated} {name}, but there are {count}.",
                    MANIFEST_FILE,
                )
        for name, value in (
            (KNOWLEDGE_FILE, knowledge),
            (ENTITIES_FILE, entities),
            (RELATIONSHIPS_FILE, relationships),
            (INDEX_FILE, index),
        ):
            if value and value.document_id != manifest.document_id:
                self.error("metadata", f"{name} belongs to another document ({value.document_id}).", name)
        if manifest.document_id != f"doc-{manifest.source.sha256[:16]}":
            self.error("metadata", "The document ID does not match the source checksum.", MANIFEST_FILE)
        if index:
            statuses = Counter(p.status for p in index.pages)
            if dict(statuses) != {k: v for k, v in manifest.extraction.pages_by_status.items() if v}:
                self.error("metadata", "The page statuses in the manifest and index.json differ.", MANIFEST_FILE)
            unread = any(statuses[s] for s in ("failed", "needs_ocr", "garbled"))
            if unread != (manifest.status == "partial"):
                self.error(
                    "metadata",
                    f"Status is {manifest.status!r}, which does not fit the page statuses.",
                    MANIFEST_FILE,
                )


def validate_package(path: Path | str) -> ValidationReport:
    return Validator(path).run()

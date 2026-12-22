"""PDF to Open Knowledge Format bundle, end to end."""

from __future__ import annotations

import shutil
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import DATA_VERSION, OKF_VERSION, __version__
from .chunking.semantic import build_chunks
from .compiler.concepts import BundleWriter, FileNames, log_text, table_title
from .compiler.markdown import full_text_markdown
from .compiler.package import (
    CHUNKS_FILE,
    DATA,
    ENTITIES_FILE,
    FULL_TEXT_FILE,
    INDEX_FILE,
    KNOWLEDGE_FILE,
    MANIFEST_FILE,
    PAGE_SEPARATOR,
    RAW_TEXT_FILE,
    RELATIONSHIPS_FILE,
    SOURCE_FILE,
    OkfPackage,
    record_files,
    resolve_output,
    staged_package,
    write_json,
    write_text,
)
from .config import ConvertOptions
from .errors import InputError
from .extraction.base import Progress, get_engine
from .extraction.ir import ExtractedDocument
from .extraction.reader import check_input, sha256_file
from .intelligence.classify import classify
from .intelligence.entities import EntityIndex
from .intelligence.facts import DraftFact, QuoteChecker, finalize, passage_facts, table_facts
from .intelligence.language import detect_pages
from .intelligence.llm import LlmResult, enrich
from .intelligence.relations import build_relationships
from .intelligence.sections import Section, build_sections
from .logs import get_logger
from .models import (
    DOCUMENT_TYPES,
    Chunk,
    EngineInfo,
    EntitiesFile,
    Fact,
    IndexFile,
    KnowledgeFile,
    Manifest,
    PackageCounts,
    PageRecord,
    RelationshipsFile,
    SectionRecord,
    SourceInfo,
    TableFile,
    TableRecord,
)
from .optimization.optimizer import optimize_package
from .providers.base import get_provider
from .textutil import loose, split_sentences
from .tokens import get_tokenizer

log = get_logger("pipeline")
_WEIGHTS = {
    "requirement": 1.0,
    "prohibition": 1.0,
    "definition": 1.0,
    "permission": 0.8,
    "numeric": 0.7,
    "date": 0.7,
    "statement": 0.4,
    "table_row": 0.3,
}
_UNREADABLE = ("failed", "needs_ocr", "garbled")
SUMMARY_TOKENS = 60


@dataclass(slots=True)
class ConvertResult:
    package: OkfPackage
    manifest: Manifest


class _ChunkLocator:
    """Finds the chunk that holds a passage of a section."""

    def __init__(self, chunks: list[Chunk]) -> None:
        self._by_section: dict[str, list[tuple[Chunk, str]]] = {}
        for chunk in chunks:
            self._by_section.setdefault(chunk.section_id, []).append((chunk, loose(chunk.text)))

    def __call__(self, section: Section, text: str, page: int) -> str:
        candidates = self._by_section[section.id]
        needle = loose(text)
        for chunk, content in candidates:
            if needle in content:
                return chunk.id
        return next((c.id for c, _ in candidates if c.page_start <= page <= c.page_end), candidates[0][0].id)


def _summary(section: Section, facts: list[Fact], count: Callable[[str], int]) -> str:
    """The key sentence, copied. Falls back to the opening sentence."""
    ranked = sorted(
        (f for f in facts if f.kind != "table_row" and f.origin == "extracted" and len(f.evidence) == 1),
        key=lambda f: -_WEIGHTS.get(f.kind, 0),
    )
    for fact in ranked:
        if count(fact.statement) <= SUMMARY_TOKENS:
            return fact.statement
    for passage in section.passages:
        if passage.block.kind == "paragraph":
            first = split_sentences(passage.text)[:1]
            return first[0] if first and count(first[0]) <= SUMMARY_TOKENS else ""
    return ""


def _document_warnings(document: ExtractedDocument) -> list[str]:
    warnings = list(document.warnings)
    labels = {
        "failed": "could not be read",
        "needs_ocr": "are scans that were not read (no OCR)",
        "garbled": "have an unusable text layer",
    }
    for status, label in labels.items():
        pages = [str(p.page) for p in document.pages if p.status == status]
        if pages:
            shown = ", ".join(pages[:20]) + (f" and {len(pages) - 20} more" if len(pages) > 20 else "")
            warnings.append(f"Page(s) {shown} {label}.")
    poor = [str(p.page) for p in document.pages if p.ocr_confidence is not None and p.ocr_confidence < 0.7]
    if poor:
        warnings.append(f"OCR confidence is low on page(s) {', '.join(poor[:20])}; check them against the PDF.")
    return warnings


def convert(
    source: Path | str,
    output: Path | str | None = None,
    options: ConvertOptions | None = None,
    force: bool = False,
    progress: Progress | None = None,
) -> ConvertResult:
    """Convert one PDF and return the finished bundle."""
    source, options = Path(source), options or ConvertOptions()
    if options.document_type is not None and options.document_type not in DOCUMENT_TYPES:
        raise InputError(
            f"Unknown document type {options.document_type!r}.",
            hint=f"Use one of: {', '.join(DOCUMENT_TYPES)}.",
        )
    check_input(source, options)
    tokenizer = get_tokenizer(options.tokenizer)
    provider = get_provider(options.llm_provider, options.llm_model)  # fail before the slow work
    target = resolve_output(source, Path(output) if output is not None else None)

    with staged_package(target, force) as root:
        old_log = target / "log.md"
        history = old_log.read_text(encoding="utf-8") if old_log.is_file() else None
        names = FileNames()
        # Work from a private copy, so checksum and content always belong together.
        copy = root / SOURCE_FILE
        copy.parent.mkdir(parents=True)
        shutil.copyfile(source, copy)
        checksum, size = sha256_file(copy), copy.stat().st_size
        document_id = f"doc-{checksum[:16]}"
        document = get_engine(options.engine).extract(copy, options, progress)
        sections = build_sections(document)
        raw_pages = {p.page: p.raw_text for p in document.pages}
        checker = QuoteChecker(raw_pages)
        chunks = build_chunks(
            sections, document_id, source.name, tokenizer, options.chunk_tokens, options.max_chunk_tokens
        )
        by_id = {s.id: s for s in sections}
        chunk_ids: dict[str, list[str]] = {}
        for chunk in chunks:
            chunk_ids.setdefault(chunk.section_id, []).append(chunk.id)

        # Facts and entities
        quality = {p.page: p.ocr_confidence if p.ocr_confidence is not None else 1.0 for p in document.pages}
        locate = _ChunkLocator(chunks)
        drafts: list[DraftFact] = []
        tables: list[TableRecord] = []
        table_ids: dict[int, str] = {}
        for section in sections:
            drafts += passage_facts(section, section.passages, locate, quality)
            for passage in section.passages:
                table = passage.block.table
                if table is None:
                    continue
                identifier = f"tbl-{len(tables) + 1:04d}"
                table_ids[id(passage.block)] = identifier
                cells = [c for row in table.rows for c in row]
                entry = TableRecord(
                    id=identifier,
                    caption=table.caption,
                    section_id=section.id,
                    page=passage.block.page,
                    rows=len(table.rows),
                    columns=len(table.header),
                    file="",
                    data_file=f"{DATA}/tables/{identifier}.json",
                    empty_cell_ratio=round(sum(not c for c in cells) / len(cells), 3) if cells else 0.0,
                )
                entry.file = names.new("tables", table_title(entry), identifier)
                tables.append(entry)
                data = TableFile(
                    id=identifier,
                    document_id=document_id,
                    caption=table.caption,
                    section_id=section.id,
                    page=passage.block.page,
                    header=table.header,
                    rows=table.rows,
                )
                write_json(root, entry.data_file, data)
                drafts += table_facts(section, passage, identifier, locate, quality)

        index = EntityIndex()
        index.learn_acronyms(p.text for s in sections for p in s.passages)
        for draft in drafts:
            if draft.term:
                index.add("term", draft.term, draft.evidence[0][0], draft.chunk_id)
        for chunk in chunks:
            index.scan(chunk.text, chunk.page_start, chunk.id)
        facts, rejected = finalize(drafts, checker, index)
        if rejected:
            log.info("facts dropped because their quote did not match the page text", extra={"count": rejected})
        _set_priorities(chunks, facts, tokenizer.count)

        llm = LlmResult()
        llm_info = None
        if provider is not None:
            llm = enrich(provider, chunks, by_id, checker, options.llm_max_chunks)
            before = len(facts)
            facts, _ = finalize([*drafts, *llm.drafts], checker, index)
            llm_info = llm.info(provider, len(facts) - before)
        _link_terms(facts, index)
        relationships = build_relationships(sections, tables, facts, index, checker)

        # Index
        facts_by_section: dict[str, list[Fact]] = {}
        for fact in facts:
            facts_by_section.setdefault(fact.section_id, []).append(fact)
        tokens_by_section = Counter[str]()
        for chunk in chunks:
            tokens_by_section[chunk.section_id] += chunk.token_count
        records = [
            SectionRecord(
                id=s.id,
                title=s.title,
                level=len(s.path),
                number=s.number,
                path=s.path,
                parent_id=s.parent.id if s.parent else None,
                page_start=s.page_start,
                page_end=s.page_end,
                token_count=tokens_by_section[s.id],
                summary=_summary(s, facts_by_section.get(s.id, []), tokenizer.count),
                interpretation=llm.interpretations.get(s.id),
                file=names.new("sections", s.title, s.id),
                chunk_ids=chunk_ids.get(s.id, []),
                table_ids=[t.id for t in tables if t.section_id == s.id],
            )
            for s in sections
        ]
        page_sections: dict[int, list[str]] = {}
        page_chunks: dict[int, list[str]] = {}
        for record in records:
            for number in range(record.page_start, record.page_end + 1):
                page_sections.setdefault(number, []).append(record.id)
        for chunk in chunks:
            for number in range(chunk.page_start, chunk.page_end + 1):
                page_chunks.setdefault(number, []).append(chunk.id)
        index_file = IndexFile(
            document_id=document_id,
            sections=records,
            tables=tables,
            running_lines=document.running_lines,
            pages=[
                PageRecord(
                    page=p.page,
                    status=p.status,
                    char_count=len(p.raw_text),
                    ocr_confidence=p.ocr_confidence,
                    error=p.error,
                    section_ids=page_sections.get(p.page, []),
                    chunk_ids=page_chunks.get(p.page, []),
                )
                for p in document.pages
            ],
        )

        # Manifest
        language, languages = detect_pages([p.raw_text for p in document.pages])
        title = document.title or source.stem
        sample = "\n".join(p.raw_text for p in document.pages[:40])
        kind, kind_confidence = (options.document_type, 1.0) if options.document_type else classify(title, sample)
        statuses = Counter[str](p.status for p in document.pages)
        manifest = Manifest(
            data_version=DATA_VERSION,
            okf_version=OKF_VERSION,
            generator=f"pdf2okf/{__version__}",
            document_id=document_id,
            title=title,
            document_type=kind,
            document_type_confidence=kind_confidence,
            language=options.language or language,
            languages=languages,
            page_count=len(document.pages),
            source=SourceInfo(
                filename=source.name,
                sha256=checksum,
                size_bytes=size,
                included=options.include_original,
                metadata=document.metadata,
            ),
            extraction=EngineInfo(
                name=document.engine,
                version=document.engine_version,
                ocr_engine=document.ocr_engine,
                ocr_languages=options.ocr_languages if document.ocr_engine else None,
                pages_by_status=dict(statuses),
            ),
            processed_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            status="partial" if any(statuses[s] for s in _UNREADABLE) else "complete",
            warnings=[*_document_warnings(document), *llm.warnings],
            counts=PackageCounts(
                sections=len(sections),
                chunks=len(chunks),
                tables=len(tables),
                facts=len(facts),
                entities=len(index.entities),
                relationships=len(relationships),
            ),
            tokenizer=tokenizer.info,
            llm=llm_info,
            files={},
        )

        # Files
        write_text(
            root,
            RAW_TEXT_FILE,
            PAGE_SEPARATOR.join(p.raw_text.replace(PAGE_SEPARATOR, " ") for p in document.pages),
        )
        write_text(root, CHUNKS_FILE, "".join(c.model_dump_json() + "\n" for c in chunks))
        write_json(root, KNOWLEDGE_FILE, KnowledgeFile(document_id=document_id, facts=facts))
        write_json(
            root,
            ENTITIES_FILE,
            EntitiesFile(document_id=document_id, entities=list(index.entities.values())),
        )
        write_json(
            root,
            RELATIONSHIPS_FILE,
            RelationshipsFile(document_id=document_id, relationships=relationships),
        )
        blocks = {table_ids[id(p.block)]: p.block.table for s in sections for p in s.passages if p.block.table}
        index_file.concepts = BundleWriter(
            root,
            manifest,
            index_file,
            sections,
            blocks,
            table_ids,
            facts,
            list(index.entities.values()),
            relationships,
            chunks,
            names,
        ).write()
        manifest.counts.concepts = len(index_file.concepts)
        write_text(root, "log.md", log_text(manifest, history))
        write_text(root, FULL_TEXT_FILE, full_text_markdown(sections, manifest, table_ids))
        write_json(root, INDEX_FILE, index_file)
        if not options.include_original:
            copy.unlink()
            copy.parent.rmdir()
        manifest.files = record_files(root)
        write_json(root, MANIFEST_FILE, manifest)
        if options.optimize:
            optimize_package(OkfPackage(root), options.tokenizer, options.token_budget)
    package = OkfPackage(target)
    log.info("converted", extra={"document": document_id, "package": str(target)})
    return ConvertResult(package, package.manifest)


def _link_terms(facts: list[Fact], index: EntityIndex) -> None:
    """Connect each definition to the term it defines."""
    terms = [(e.name.casefold(), e.id) for e in index.entities.values() if e.type == "term"]
    for fact in facts:
        if fact.kind == "definition":
            opening = fact.statement.casefold()[:80]
            fact.entity_ids += [i for name, i in terms if name in opening and i not in fact.entity_ids]


def _set_priorities(chunks: list[Chunk], facts: list[Fact], count: Callable[[str], int]) -> None:
    value: dict[str, float] = {}
    for fact in facts:
        value[fact.chunk_id] = value.get(fact.chunk_id, 0.0) + _WEIGHTS.get(fact.kind, 0.3)
    for position, chunk in enumerate(chunks):
        if chunk.duplicate_of:
            chunk.priority = 0.05
            continue
        density = value.get(chunk.id, 0.0) / max(chunk.token_count / 80, 1.0)
        chunk.priority = round(min(0.2 + 0.7 * min(density, 1.0) + (0.1 if position == 0 else 0.0), 1.0), 2)

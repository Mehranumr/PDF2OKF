"""Duplicate detection, the compact document, and token measurements.

Works from package files alone, so ``pdf2okf optimize`` can be repeated with another budget.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from ..compiler.markdown import escape
from ..compiler.package import (
    COMPACT_FILE,
    FULL_TEXT_FILE,
    OPTIMIZATION_FILE,
    RAW_TEXT_FILE,
    OkfPackage,
    update_manifest,
    write_json,
    write_text,
)
from ..models import (
    Chunk,
    ContextFit,
    DuplicateGroup,
    IndexFile,
    Manifest,
    OptimizationReport,
    SectionRecord,
    TokenRow,
)
from ..textutil import loose, squash, words
from ..tokens import Tokenizer, get_tokenizer

MIN_DUPLICATE_TOKENS = 15
NEAR_THRESHOLD = 0.6
SHINGLE = 3
WINDOWS = (8_000, 32_000, 128_000, 200_000, 1_000_000)
SEARCH_RESULTS = 5
# Near duplicates are removed only if they differ in nothing but these words. Anything else, such as
# another amount, date, name or modal verb, may be the point of the sentence.
_TRIVIAL = frozenset(("the", "a", "an", "this", "that", "these", "those"))
_VALUE = re.compile(r"\d+(?:[.,:/\-]\d+)*")


@dataclass(slots=True)
class Paragraph:
    chunk_id: str
    page: int
    text: str
    tokens: int
    repeats_page: int | None = None
    shingles: frozenset[tuple[str, ...]] = field(default_factory=frozenset)


def split_paragraphs(chunk: Chunk, tokenizer: Tokenizer) -> list[Paragraph]:
    if chunk.kind == "table" or "```" in chunk.text:
        parts = [chunk.text]
    else:
        parts = [p for p in chunk.text.split("\n\n") if p.strip()]
    return [Paragraph(chunk.id, chunk.page_start, p, tokenizer.count(p)) for p in parts]


def _differs_in_meaning(a: str, b: str) -> bool:
    left, right = Counter(words(a)), Counter(words(b))
    return any(w not in _TRIVIAL for w in [*(left - right), *(right - left)])


def find_duplicates(paragraphs: list[Paragraph]) -> list[DuplicateGroup]:
    groups: dict[tuple[int, str], DuplicateGroup] = {}
    exact: dict[str, int] = {}
    by_shingle: dict[tuple[str, ...], list[int]] = defaultdict(list)

    def note(kind: str, original: int, copy: Paragraph, removed: bool, score: float) -> None:
        kept = paragraphs[original]
        group = groups.get((original, f"{kind}{removed}"))
        if group:
            group.duplicate_pages.append(copy.page)
            group.similarity = min(group.similarity, score)
        else:
            groups[(original, f"{kind}{removed}")] = DuplicateGroup(
                kind="exact" if kind == "exact" else "near",
                kept=kept.chunk_id,
                kept_page=kept.page,
                duplicate_pages=[copy.page],
                removed=removed,
                similarity=score,
                preview=squash(kept.text)[:120],
            )
        if removed:
            copy.repeats_page = kept.page

    for i, paragraph in enumerate(paragraphs):
        if paragraph.tokens < MIN_DUPLICATE_TOKENS:
            continue
        key = loose(paragraph.text)
        if key in exact:
            note("exact", exact[key], paragraph, True, 1.0)
            continue
        exact[key] = i
        tokens = words(paragraph.text)
        paragraph.shingles = frozenset(zip(*(tokens[k:] for k in range(SHINGLE)), strict=False))
        shared: Counter[int] = Counter()
        for shingle in paragraph.shingles:
            shared.update(by_shingle[shingle])
        best, score = -1, 0.0
        for other, common in shared.items():
            similarity = common / (len(paragraph.shingles) + len(paragraphs[other].shingles) - common)
            if similarity > score:
                best, score = other, similarity
        if score >= NEAR_THRESHOLD:
            removable = not _differs_in_meaning(paragraphs[best].text, paragraph.text)
            note("near", best, paragraph, removable, round(score, 3))
            if removable:
                continue
        for shingle in paragraph.shingles:
            if len(by_shingle[shingle]) < 50:  # boilerplate shingles would make this quadratic
                by_shingle[shingle].append(i)
    return list(groups.values())


def _render(
    sections: list[SectionRecord],
    by_chunk: dict[str, list[Paragraph]],
    keep: set[str],
    manifest: Manifest,
    total: int,
) -> str:
    omitted = total - len(keep)
    parts = [f"# {escape(manifest.title)}\n"]
    if omitted:
        parts.append(
            f"Partial text: {omitted} of {total} chunks were left out to fit a token budget. "
            "See optimization.json for their IDs and full.md for the full text.\n"
        )
    for section in sections:
        chunk_ids = [c for c in section.chunk_ids if c in keep]
        if section.chunk_ids and not chunk_ids:
            continue
        # Container sections stay as headings so that the outline remains readable.
        pages = (
            f"{section.page_start}"
            if section.page_start == section.page_end
            else f"{section.page_start}-{section.page_end}"
        )
        parts.append(f"{'#' * min(section.level + 1, 6)} {escape(section.title)} (p. {pages})\n")
        for chunk_id in chunk_ids:
            for paragraph in by_chunk[chunk_id]:
                if paragraph.repeats_page is not None:
                    parts.append(f"[Repeats text on p. {paragraph.repeats_page}: {squash(paragraph.text)[:40]}...]\n")
                else:
                    parts.append(_escape_keeping_code(paragraph.text) + "\n")
    return "\n".join(parts)


def _escape_keeping_code(text: str) -> str:
    return text if text.startswith("```") else escape(text)


def _values(text: str) -> set[str]:
    return set(_VALUE.findall(text))


def _source_values(raw_pages: dict[int, str], index: IndexFile) -> set[str]:
    """Numbers in the raw text, leaving out running headers and page numbers."""
    from ..extraction.layout import running_key

    running = {(p, running_key(line.text, line.pages[0])) for line in index.running_lines for p in line.pages}
    found: set[str] = set()
    for page, text in raw_pages.items():
        kept = [x for x in text.splitlines() if (page, running_key(x, page)) not in running]
        found |= _values("\n".join(kept))
    return found


def _recommend(window: int, full: int, compact: int, index_tokens: int) -> ContextFit:
    room = window // 2  # leave half for instructions, other context and the answer
    if full <= room:
        advice = "Reading the full text (pdf2okf read --full) is fine; search is still cheaper for a single question."
    elif compact <= room:
        advice = "Read the compact text (pdf2okf read --compact), and cite from sections/."
    elif index_tokens <= room:
        advice = "Start with document.md, then search or open single sections."
    else:
        advice = "Use search only; even the outline is large for this window."
    return ContextFit(window=window, full_document_fits=full <= room, recommendation=advice)


def optimize_package(
    package: OkfPackage, tokenizer_name: str | None = None, budget: int | None = None
) -> OptimizationReport:
    """Write compact.md and optimization.json, and refresh the manifest checksums."""
    manifest, index = package.manifest, package.index
    tokenizer = get_tokenizer(tokenizer_name or manifest.tokenizer.name)
    chunks = package.chunks
    paragraphs: list[Paragraph] = []
    by_chunk: dict[str, list[Paragraph]] = {}
    for chunk in chunks:
        by_chunk[chunk.id] = split_paragraphs(chunk, tokenizer)
        paragraphs += by_chunk[chunk.id]
    duplicates = find_duplicates(paragraphs)

    keep = {c.id for c in chunks}
    compact = _render(index.sections, by_chunk, keep, manifest, len(chunks))
    if budget is not None and tokenizer.count(compact) > budget:
        cost = {c.id: sum(8 if p.repeats_page else p.tokens for p in by_chunk[c.id]) + 12 for c in chunks}
        keep, used = set(), tokenizer.count(_render([], by_chunk, set(), manifest, len(chunks)))
        for chunk in sorted(chunks, key=lambda c: (-c.priority, c.id)):
            if used + cost[chunk.id] <= budget:
                keep.add(chunk.id)
                used += cost[chunk.id]
        compact = _render(index.sections, by_chunk, keep, manifest, len(chunks))
        while keep and tokenizer.count(compact) > budget:  # headings cost more than estimated
            keep.remove(min((c for c in chunks if c.id in keep), key=lambda c: (c.priority, c.id)).id)
            compact = _render(index.sections, by_chunk, keep, manifest, len(chunks))

    raw_pages = package.raw_pages()
    baseline = tokenizer.count("\n".join(raw_pages.values()))
    document = tokenizer.count(package.read_text(FULL_TEXT_FILE))
    compact_tokens, index_tokens = tokenizer.count(compact), tokenizer.count(package.read_text("document.md"))
    average = sum(tokenizer.count(c.text) for c in chunks) / len(chunks) if chunks else 0

    def row(name: str, description: str, tokens: float) -> TokenRow:
        change = (tokens - baseline) / baseline * 100 if baseline else 0.0
        return TokenRow(name=name, description=description, tokens=round(tokens), change_percent=round(change, 1))

    source_values, kept_values = _source_values(raw_pages, index), _values(compact)
    missing = sorted(source_values - kept_values)
    results = min(SEARCH_RESULTS, len(chunks))
    report = OptimizationReport(
        document_id=manifest.document_id,
        tokenizer=tokenizer.info,
        token_budget=budget,
        baseline=f"{RAW_TEXT_FILE}: the raw text of every page",
        rows=[
            row("raw_text", "Baseline: raw text of every page", baseline),
            row("full.md", "Full text with headings, tables and page markers", document),
            row(
                "compact.md",
                "Without duplicates" + (f", within {budget} tokens" if budget else ""),
                compact_tokens,
            ),
            row("document.md", "Overview and outline, where an agent starts", index_tokens),
            row("search", f"One search: {results} average chunks", average * results),
        ],
        duplicates=duplicates,
        omitted_chunk_ids=[c.id for c in chunks if c.id not in keep],
        preservation={
            "values_in_source": len(source_values),
            "values_kept": len(source_values & kept_values),
        },
        missing_values=missing[:200],
        context_recommendations=[_recommend(w, document, compact_tokens, index_tokens) for w in WINDOWS],
    )
    write_text(package.path, COMPACT_FILE, compact)
    write_json(package.path, OPTIMIZATION_FILE, report)
    update_manifest(package, (COMPACT_FILE, OPTIMIZATION_FILE))
    package.__dict__.pop("optimization", None)
    return report

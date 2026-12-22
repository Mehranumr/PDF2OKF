"""Chunking along sections, paragraphs and topic shifts. Never by character count.

Similarity between neighbouring paragraphs is lexical (cosine over content words), so it needs no
model. It only decides *where* inside a section to cut; the section itself is a hard boundary.
"""

from __future__ import annotations

import itertools
import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Literal

from ..intelligence.sections import Section
from ..models import Chunk
from ..textutil import loose, sha256_text, split_sentences, words
from ..tokens import Tokenizer

ChunkKind = Literal["text", "list", "table", "mixed"]
_COMMON = frozenset(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "is",
        "are",
        "be",
        "by",
        "for",
        "on",
        "with",
        "that",
        "this",
        "it",
        "as",
        "at",
        "from",
        "not",
        "any",
        "all",
        "its",
        "their",
        "which",
        "shall",
        "must",
        "may",
        "will",
        "can",
        "has",
        "have",
        "was",
        "were",
        "been",
        "than",
        "then",
        "into",
        "such",
        "other",
        "each",
        "if",
        "no",
    ]
)


@dataclass(slots=True)
class Unit:
    text: str
    kind: ChunkKind
    page_start: int
    page_end: int
    tokens: int
    glue: bool = False  # must stay with the unit before it
    vector: Counter[str] = field(default_factory=Counter)


def table_markdown(header: list[str], rows: list[list[str]], caption: str | None = None) -> str:
    def line(cells: list[str]) -> str:
        return "| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |"

    body = [line(header), "|" + "---|" * len(header), *(line(r) for r in rows)]
    return "\n".join([*([caption, ""] if caption else []), *body])


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 4 and word.endswith("s") else word


def _vector(text: str) -> Counter[str]:
    return Counter(_stem(w) for w in words(text) if len(w) > 2 and w not in _COMMON)


def similarity(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(n * b[w] for w, n in a.items())
    return dot / math.sqrt(sum(n * n for n in a.values()) * sum(n * n for n in b.values()))


def _split_text(text: str, limit: int, tokenizer: Tokenizer) -> list[str]:
    """Split at sentences; a single longer sentence is cut between words."""
    pieces: list[str] = []
    current = ""
    for sentence in split_sentences(text):
        candidate = f"{current} {sentence}".strip()
        if tokenizer.count(candidate) <= limit:
            current = candidate
            continue
        if current:
            pieces.append(current)
        current = sentence
        while tokenizer.count(current) > limit:
            tokens = current.split(" ")
            if len(tokens) == 1:  # no spaces, as in CJK text
                cut = max(1, len(current) * limit // tokenizer.count(current))
                pieces.append(current[:cut])
                current = current[cut:]
                continue
            cut = max(1, len(tokens) * limit // tokenizer.count(current))
            pieces.append(" ".join(tokens[:cut]))
            current = " ".join(tokens[cut:])
    return [*pieces, current] if current else pieces


def _units(section: Section, limit: int, tokenizer: Tokenizer) -> list[Unit]:
    units: list[Unit] = []
    for passage in section.passages:
        block, start, end = passage.block, passage.block.page, passage.page_end
        if block.table is not None:
            table = block.table
            pending: list[list[str]] = []
            empty = table_markdown(table.header, [], table.caption)
            base = tokenizer.count(empty)
            used = base
            for row in [*table.rows, None]:
                cost = tokenizer.count(" | ".join(row)) + len(row) + 1 if row is not None else 0
                if pending and (row is None or used + cost > limit):
                    text = table_markdown(table.header, pending, table.caption)  # every part repeats the header
                    units.append(Unit(text, "table", start, end, tokenizer.count(text)))
                    pending, used = [], base
                if row is not None:
                    pending.append(row)
                    used += cost
            continue
        kind: ChunkKind = "list" if block.kind == "list_item" else "text"
        text = f"```\n{passage.text}\n```" if block.kind == "code" else passage.text
        tokens = tokenizer.count(text)
        pieces = [text] if tokens <= limit else _split_text(passage.text, limit, tokenizer)
        for piece in pieces:
            introduces = bool(units) and units[-1].text.endswith(":")
            units.append(Unit(piece, kind, start, end, tokenizer.count(piece), glue=kind == "list" and introduces))
    for unit in units:
        unit.vector = _vector(unit.text)
    return units


def _join(units: list[Unit]) -> str:
    text = units[0].text
    for before, unit in itertools.pairwise(units):
        text += (
            "\n"
            if unit.kind == "list" and before.kind in ("list", "text") and (before.kind == "list" or unit.glue)
            else "\n\n"
        ) + unit.text
    return text


def _group(units: list[Unit], target: int, limit: int) -> list[list[Unit]]:
    if not units:
        return []
    cohesion = [0.0] + [similarity(a.vector, b.vector) for a, b in itertools.pairwise(units)]
    inner = cohesion[1:]
    mean = sum(inner) / len(inner) if inner else 0.0
    spread = math.sqrt(sum((c - mean) ** 2 for c in inner) / len(inner)) if inner else 0.0
    topic_shift = mean - spread / 2
    minimum = target // 3
    groups: list[list[Unit]] = []
    start, size = 0, units[0].tokens
    i = 1
    while i < len(units):
        unit = units[i]
        if size + unit.tokens > limit:
            # Cut at the weakest link that leaves a reasonable chunk on the left.
            choices, total = [], 0
            for j in range(start + 1, i + 1):
                total += units[j - 1].tokens
                if total >= minimum and not units[j].glue:
                    choices.append((cohesion[j], -j))
            cut = -min(choices)[1] if choices else i
        elif (not unit.glue and size >= target) or (
            size >= minimum and not unit.glue and cohesion[i] < topic_shift and unit.kind != "list"
        ):
            cut = i
        else:
            size += unit.tokens
            i += 1
            continue
        groups.append(units[start:cut])
        start = cut
        size = sum(u.tokens for u in units[start:i])
        if start == i:
            size = unit.tokens
            i += 1
    groups.append(units[start:])
    # A short tail belongs with its neighbour if there is room.
    if len(groups) > 1:
        tail, before = sum(u.tokens for u in groups[-1]), sum(u.tokens for u in groups[-2])
        if tail < minimum and tail + before <= limit:
            groups[-2:] = [groups[-2] + groups[-1]]
    return groups


def build_chunks(
    sections: list[Section], document_id: str, source_name: str, tokenizer: Tokenizer, target: int, limit: int
) -> list[Chunk]:
    chunks: list[Chunk] = []
    first_with: dict[str, str] = {}
    for section in sections:
        for group in _group(_units(section, limit, tokenizer), target, limit):
            text = _join(group)
            kinds = {u.kind for u in group}
            identifier = f"chk-{len(chunks) + 1:05d}"
            digest = sha256_text(loose(text))
            chunks.append(
                Chunk(
                    id=identifier,
                    document_id=document_id,
                    source_document=source_name,
                    section_id=section.id,
                    section_title=section.title,
                    section_path=section.path,
                    page_start=min(u.page_start for u in group),
                    page_end=max(u.page_end for u in group),
                    kind=kinds.pop() if len(kinds) == 1 else "mixed",
                    text=text,
                    token_count=tokenizer.count(text),
                    content_sha256=digest,
                    duplicate_of=first_with.get(digest),
                )
            )
            first_with.setdefault(digest, identifier)
    return chunks

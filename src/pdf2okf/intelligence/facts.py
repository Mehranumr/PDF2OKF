"""Rule-based fact extraction. Statements are copied, never reworded.

Sentence classification is English-only. In other languages, sentences with dates, money,
percentages or quantities are still found; the optional LLM step covers the rest.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from ..models import Evidence, Fact
from ..textutil import loose, split_sentences, words
from .entities import EntityIndex, find_entities
from .sections import Passage, Section

_DEFINITION = re.compile(
    r"^(?:the (?:term|expression) )?[\"“”'‘]?(?P<term>[^\"“”'‘’,.;:]{2,60}?)[\"“”'’]?\s+"
    r"(?:means|shall mean|refers to|is defined as|are defined as|denotes)\b",
    re.I,
)
_NOT_A_TERM = {"this", "that", "these", "those", "it", "which", "what", "there", "they", "he", "she", "we", "and", "or"}
_PROHIBITION = re.compile(
    r"\b(?:must|shall|may|should|can) not\b|\bcannot\b|\b(?:is|are) (?:strictly )?(?:prohibited|forbidden)\b"
    r"|\bnot (?:permitted|allowed)\b|\bno (?:person|employee|company|party|one) (?:shall|may|must)\b",
    re.I,
)
_REQUIREMENT = re.compile(
    r"\b(?:must|shall)\b|\b(?:is|are) (?:required|obliged|obligated) to\b|\bhas to\b|\bhave to\b"
    r"|\b(?:is|are) (?:mandatory|compulsory|required)\b",
    re.I,
)
# Lower-case "may" only, so the month is not a permission.
_SPECULATIVE = (
    r"(?:take|be|have|vary|occur|cause|result|lead|contain|include|differ|change|affect|indicate|reflect|become)\b"
)
_PERMISSION = re.compile(
    rf"\bmay (?!not\b|{_SPECULATIVE})|\bmay be (?:used|submitted|filed|made|requested|extended|appealed)\b"
    r"|\b(?:is|are) (?:entitled|permitted|allowed|eligible) to\b"
)
_CLAIM = re.compile(
    r"\b(?:we|results?|findings?|study|analysis|data|evidence)\b.{0,40}\b(?:show|shows|showed|found|find|demonstrate|"
    r"indicate|indicates|suggest|suggests|conclude|achieves?|outperforms?|propose|present)\b",
    re.I,
)
_HEDGE = re.compile(
    rf"\bmay {_SPECULATIVE}|\b(?:might|could|approximately|approx\.|roughly|about \d|around \d|estimated|expected to|"
    r"usually|typically|generally|likely|possibly|probably|appears?|suggests?|anticipated|subject to change)\b"
)
_BASE = {
    "definition": 0.9,
    "requirement": 0.9,
    "prohibition": 0.9,
    "permission": 0.75,
    "numeric": 0.85,
    "date": 0.85,
    "table_row": 0.85,
    "statement": 0.6,
}


@dataclass(slots=True)
class DraftFact:
    kind: str
    statement: str
    evidence: list[tuple[int, str]]
    section: Section
    chunk_id: str
    confidence: float
    uncertain: bool = False
    table_id: str | None = None
    entity_ids: list[str] = field(default_factory=list)
    term: str | None = None
    origin: str = "extracted"


def classify_sentence(sentence: str) -> tuple[str | None, str | None]:
    """The fact kind and, for definitions, the defined term."""
    definition = _DEFINITION.match(sentence)
    if (
        definition
        and len(definition["term"].split()) <= 7
        and definition["term"].split()[0].casefold() not in _NOT_A_TERM
    ):
        return "definition", re.sub(r"^(?:an?|the) ", "", definition["term"].strip(), flags=re.I)
    if _PROHIBITION.search(sentence):
        return "prohibition", None
    if _REQUIREMENT.search(sentence):
        return "requirement", None
    if _PERMISSION.search(sentence):
        return "permission", None
    kinds = {f.type for f in find_entities(sentence)}
    if kinds & {"money", "percentage", "quantity"}:
        return "numeric", None
    if "date" in kinds:
        return "date", None
    return ("statement", None) if _CLAIM.search(sentence) else (None, None)


def _confidence(kind: str, statement: str, quality: float) -> float:
    value = _BASE[kind] * quality
    if len(statement.split()) > 60 or len(statement.split()) < 4:
        value *= 0.85
    return round(value, 2)


def sentences_with_offsets(text: str) -> list[tuple[int, int, str]]:
    result, cursor = [], 0
    for sentence in split_sentences(text):
        start = text.index(sentence, cursor)
        cursor = start + len(sentence)
        result.append((start, cursor, sentence))
    return result


def passage_facts(
    section: Section,
    passages: list[Passage],
    chunk_for: Callable[[Section, str, int], str],
    quality: dict[int, float],
) -> list[DraftFact]:
    drafts: list[DraftFact] = []
    intro: tuple[str, str, list[tuple[int, str]]] | None = None  # kind, sentence, quotes
    for passage in passages:
        kind = passage.block.kind
        if kind in ("table", "code"):
            intro = None
            continue
        if kind == "list_item" and intro:
            quotes = [*intro[2], *passage.quotes(0, len(passage.text))]
            statement = f"{intro[1]} {passage.text}"
            pages = min(quality.get(p, 1.0) for p, _ in quotes)
            drafts.append(
                DraftFact(
                    intro[0],
                    statement,
                    quotes,
                    section,
                    chunk_for(section, passage.text, passage.block.page),
                    _confidence(intro[0], statement, pages),
                    bool(_HEDGE.search(statement)),
                )
            )
            continue
        if kind != "list_item":
            intro = None
        for start, end, sentence in sentences_with_offsets(passage.text):
            if len(words(sentence)) < 3:
                continue
            fact_kind, term = classify_sentence(sentence)
            if fact_kind is None:
                continue
            quotes = passage.quotes(start, end)
            if sentence.endswith(":") and end == len(passage.text):
                if fact_kind in ("requirement", "prohibition", "permission"):
                    intro = (fact_kind, sentence, quotes)
                continue  # an introduction is not a fact without its list
            pages = min(quality.get(p, 1.0) for p, _ in quotes)
            drafts.append(
                DraftFact(
                    fact_kind,
                    sentence,
                    quotes,
                    section,
                    chunk_for(section, sentence, passage.block.page),
                    _confidence(fact_kind, sentence, pages),
                    bool(_HEDGE.search(sentence)),
                    term=term,
                )
            )
    return drafts


def table_facts(
    section: Section,
    passage: Passage,
    table_id: str,
    chunk_for: Callable[[Section, str, int], str],
    quality: dict[int, float],
) -> list[DraftFact]:
    table = passage.block.table
    if table is None or sum(bool(h) for h in table.header) < 2:
        return []  # without headers a row has no meaning of its own
    drafts, page = [], passage.block.page
    for row in table.rows:
        pairs = [(h, c) for h, c in zip(table.header, row, strict=True) if c]
        if len(pairs) < 2:
            continue
        statement = "; ".join(f"{h}: {c}" if h else c for h, c in pairs)
        drafts.append(
            DraftFact(
                "table_row",
                statement,
                [(page, " | ".join(c for _, c in pairs))],
                section,
                chunk_for(section, pairs[0][1], page),
                _confidence("table_row", statement, quality.get(page, 1.0)),
                table_id=table_id,
            )
        )
    return drafts


class QuoteChecker:
    """Checks quotes against the raw page text, the same way the validator does."""

    def __init__(self, raw_pages: dict[int, str]) -> None:
        self._raw = raw_pages
        self._cache: dict[int, str] = {}

    def page(self, number: int) -> str:
        if number not in self._cache:
            self._cache[number] = loose(self._raw.get(number, ""))
        return self._cache[number]

    def holds(self, page: int, quote: str, cells: bool = False) -> bool:
        parts = quote.split(" | ") if cells else [quote]
        return all(loose(p) in self.page(page) for p in parts) and any(loose(p) for p in parts)


def finalize(drafts: list[DraftFact], checker: QuoteChecker, index: EntityIndex) -> tuple[list[Fact], int]:
    """Merge repeated statements, drop facts whose quote is not in the source, assign IDs."""
    facts: dict[str, Fact] = {}
    rejected = 0
    for draft in drafts:
        if not all(checker.holds(p, q, draft.table_id is not None) for p, q in draft.evidence):
            rejected += 1
            continue
        key = loose(draft.statement)
        evidence = [Evidence(page=p, quote=q) for p, q in draft.evidence]
        if key in facts:
            known = facts[key].evidence
            known += [e for e in evidence if (e.page, e.quote) not in {(k.page, k.quote) for k in known}]
            continue
        page = draft.evidence[0][0]
        entity_ids = index.scan(draft.statement, page, draft.chunk_id, count=False)
        facts[key] = Fact(
            id=f"fact-{len(facts) + 1:05d}",
            kind=draft.kind,
            topic=draft.section.title,
            statement=draft.statement,
            origin="llm" if draft.origin == "llm" else "extracted",
            source_page=page,
            section_id=draft.section.id,
            section=" > ".join(draft.section.path),
            chunk_id=draft.chunk_id,
            table_id=draft.table_id,
            confidence=draft.confidence,
            uncertain=draft.uncertain,
            evidence=evidence,
            entity_ids=entity_ids,
        )
    return list(facts.values()), rejected

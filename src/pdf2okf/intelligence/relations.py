"""Cross-references and relations that the text states outright."""

from __future__ import annotations

import re
from collections import Counter

from ..models import Evidence, Fact, Relationship, TableRecord
from ..textutil import squash
from .entities import EntityIndex, find_entities
from .facts import QuoteChecker, sentences_with_offsets
from .sections import Section

_REFERENCE = re.compile(
    r"\b(section|clause|article|chapter|part|schedule|annex(?:ure)?|appendix|table|paragraph)s?\s+"
    r"(\d+(?:\.\d+)*|[IVXLC]+\b|[A-Z]\b)",
    re.I,
)
_EXTERNAL = re.compile(r"^(?:\s*\([\w]+\))*\s+(?:of|under|in)\s+(?:the\s+)?(?!this\b)[A-Z]")
_LEGAL_VERB = re.compile(
    r"\b(?P<amends>amend(?:s|ed|ing)?)\b|\b(?P<repeals>repeal(?:s|ed|ing)?)\b|"
    r"\b(?P<supersedes>supersede[sd]?|replace[sd]?)\b|\b(?P<implements>implement(?:s|ed|ing)?|gives effect to)\b",
    re.I,
)
_PASSIVE = re.compile(r"\b(?:is|are|was|were|been|be)\s+(?:hereby\s+)?$", re.I)


def _number_map(sections: list[Section]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for section in sections:
        if section.number:
            mapping.setdefault(section.number.casefold(), section.id)
            if section.number[0].isdigit():
                for word in ("section", "clause", "article", "paragraph", "chapter"):
                    mapping.setdefault(f"{word} {section.number}", section.id)
    return mapping


def build_relationships(
    sections: list[Section],
    tables: list[TableRecord],
    facts: list[Fact],
    index: EntityIndex,
    checker: QuoteChecker,
) -> list[Relationship]:
    result: list[Relationship] = []
    seen: set[tuple[str, str, str]] = set()
    numbers = _number_map(sections)
    table_numbers = {}
    for table in tables:
        match = re.match(r"table\s+([\w.\-]+?)[.:]?(?:\s|$)", table.caption or "", re.I)
        if match:
            table_numbers[match.group(1).casefold()] = table.id

    def add(kind: str, source: str, target: str | None, text: str, confidence: float, page: int, quote: str) -> None:
        key = (kind, source, target or text.casefold())
        if key in seen or source == target or not checker.holds(page, quote):
            return
        seen.add(key)
        result.append(
            Relationship(
                id=f"rel-{len(result) + 1:05d}",
                type=kind,
                source_id=source,
                target_id=target,
                target_text=text,
                confidence=confidence,
                evidence=Evidence(page=page, quote=quote),
            )
        )

    laws = {name.casefold(): e.id for e in index.entities.values() if e.type == "law" for name in (e.name, *e.aliases)}
    for section in sections:
        for passage in section.passages:
            if passage.block.kind in ("table", "code"):
                continue
            for start, end, sentence in sentences_with_offsets(passage.text):
                quotes = passage.quotes(start, end)
                page, quote = quotes[0]
                for match in _REFERENCE.finditer(sentence):
                    word, number = match.group(1).lower(), match.group(2)
                    if match.group(1)[0].islower() and not number[0].isdigit():
                        continue  # "part A" in running text is rarely a reference
                    text = squash(match.group())
                    if word == "table":
                        target = table_numbers.get(number.casefold())
                    elif _EXTERNAL.match(sentence[match.end() :]):
                        law = next((f for f in find_entities(sentence[match.end() :]) if f.type == "law"), None)
                        target = laws.get(law.name.casefold()) if law else None
                        text = f"{text} of the {law.name}" if law else text
                    else:
                        target = numbers.get(f"{word} {number}".casefold())
                    add("references", section.id, target, text, 0.9 if target else 0.6, page, quote)
                verb = _LEGAL_VERB.search(sentence)
                if verb:
                    kind = str(verb.lastgroup)
                    before = [f for f in find_entities(sentence[: verb.start()]) if f.type == "law"]
                    after = [f for f in find_entities(sentence[verb.end() :]) if f.type == "law"]
                    passive = bool(_PASSIVE.search(sentence[: verb.start()]))
                    subject, target_law = (after, before) if passive else (before, after)
                    if target_law:
                        target = laws.get(target_law[0].name.casefold())
                        source = laws.get(subject[-1].name.casefold()) if subject else None
                        add(kind, source or section.id, target, target_law[0].name, 0.7, page, quote)

    terms = {e.name.casefold(): e.id for e in index.entities.values() if e.type == "term"}
    pairs: Counter[tuple[str, str]] = Counter()
    first: dict[tuple[str, str], Fact] = {}
    names = {e.id: e for e in index.entities.values()}
    for fact in facts:
        if fact.kind == "definition":
            for term, identifier in terms.items():
                if identifier in fact.entity_ids and term in fact.statement.casefold():
                    add(
                        "defines",
                        fact.section_id,
                        identifier,
                        names[identifier].name,
                        0.9,
                        fact.evidence[0].page,
                        fact.evidence[0].quote,
                    )
        linked = [i for i in fact.entity_ids if names[i].type in ("organization", "law", "standard", "person")]
        for i, a in enumerate(linked):
            for b in linked[i + 1 :]:
                pair = (a, b) if a < b else (b, a)
                pairs[pair] += 1
                first.setdefault(pair, fact)
    for (a, b), count in pairs.items():
        if count >= 2:
            evidence = first[(a, b)].evidence[0]
            add("co_occurs", a, b, names[b].name, 0.5, evidence.page, evidence.quote)
    return result

"""Rule-based entity recognition. Precision over recall: a missed name can still be searched."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from ..models import Entity, EntityMention
from ..textutil import squash

_MONTHS = {
    m: i
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        1,
    )
}
_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
_NUM = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_CAP = r"[A-Z][A-Za-z\u00c0-\u024f&'’\-]*"
_LINK = r"(?:of|and|for|the|on|in|&|to)"
_ORG_WORD = (
    r"(?:Authority|Ministry|Commission|Department|Agency|Bureau|Registry|Council|Committee|Board|Bank|University|"
    r"Institute|Institution|Association|Corporation|Company|Foundation|Federation|Organi[sz]ation|Court|Office|"
    r"Ltd\.?|Limited|Inc\.?|LLC|LLP|PLC|GmbH|Corp\.?|S\.A\.)"
)
_LAW_WORD = r"(?:Act|Ordinance|Regulations?|Rules|Directive|Constitution|Treaty|Convention)"

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("url", re.compile(r"\bhttps?://[^\s<>\"')\]]+|\bwww\.[^\s<>\"')\]]+")),
    (
        "date",
        re.compile(
            rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH},?\s+\d{{4}}\b|\b{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}\b"
            rf"|\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}}[/.]\d{{1,2}}[/.]\d{{4}}\b|\b\d{{1,2}}\s+{_MONTH}(?!\w)|\b{_MONTH}\s+\d{{4}}\b"
        ),
    ),
    (
        "money",
        re.compile(
            rf"(?:\b(?:USD|EUR|GBP|PKR|INR|AED|SAR|CNY|JPY|CAD|AUD|CHF|Rs\.?)\s?|[$€£¥₹]\s?)(?:{_NUM})(?:\s?(?:million|billion|trillion|thousand|lakh|crore)\b)?"
            rf"|\b(?:{_NUM})\s?(?:million |billion )?(?:USD|EUR|GBP|PKR|INR|AED|SAR|dollars|euros|pounds|rupees)\b"
        ),
    ),
    ("percentage", re.compile(rf"\b(?:{_NUM})\s?(?:%|percent\b|per cent\b)")),
    (
        "standard",
        re.compile(r"\b(?:ISO(?:/IEC)?|IEC|IEEE|RFC|EN|ASTM|NIST(?: SP)?|ANSI|DIN|BS)[ -]?\d[\w.\-:]*\b"),
    ),
    (
        "law",
        re.compile(
            rf"\b{_CAP}(?:\s+(?:{_CAP}|{_LINK}|\([A-Z][\w ]*\))){{0,8}}?\s+{_LAW_WORD}\b(?:,?\s+(?:of\s+)?\d{{4}})?|\bRegulation \([A-Z]+\) \d+/\d+"
        ),
    ),
    (
        "organization",
        re.compile(
            rf"\b{_CAP}(?:\s+(?:{_CAP}|{_LINK}|\(Pvt\.?\)|\(Private\)))*?\s+{_ORG_WORD}(?!\w)(?:\s+(?:of|for)(?:\s+(?:the\s+)?{_CAP})+(?:\s+and\s+{_CAP})?|\s+and(?:\s+{_CAP})+)?"
            rf"|\b(?:Ministry|Department|Bank|University|Government|Republic|Board|Office|Bureau)\s+(?:of|for)(?:\s+(?:the\s+)?{_CAP})+(?:\s+and\s+{_CAP})*"
        ),
    ),
    ("phone", re.compile(r"(?<!\w)\+\d{1,3}[\s\-]?(?:\(?\d{1,4}\)?[\s\-]?){2,4}\d{2,4}\b")),
    (
        "quantity",
        re.compile(
            rf"\b(?:{_NUM})[\s-]?(?:(?:working|business|calendar)\s+)?(?:days?|weeks?|months?|years?|hours?|minutes?|seconds?|kg|mg|km|cm|mm|"
            r"°C|°F|kW|kWh|MW|mV|mA|Hz|kHz|MHz|GHz|KB|MB|GB|TB|ms|µs|litres?|liters?|ml|psi|bar|kPa|members|pages|employees)(?!\w)"
            rf"|\b(?:{_NUM})\s(?:g|m|W|V|A)(?!\w)(?!\.\w)"
        ),
    ),
]
_ACRONYM = re.compile(rf"((?:{_CAP}\s+)(?:(?:{_CAP}|{_LINK})\s+){{0,7}})\(([A-Z][A-Z&]{{1,9}})\)")
_LEADING = re.compile(
    r"^(?:(?:The|A|An|Every|Each|Any|This|That|All|In|Under|By|See|Both|If|When|For|To|With|From|And|Or|Of|On|At|the|a|an|of)\s+)+"
)
_TRAILING = re.compile(rf"\s+{_LINK}$")
_GENERIC = {"company", "limited", "private company", "registered office", "head office", "office", "board"}


@dataclass(slots=True)
class Found:
    type: str
    name: str
    start: int
    end: int
    normalized: str | None = None


def normalize_date(text: str) -> str | None:
    value = squash(text)
    iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value)
    if iso:
        return value if 1 <= int(iso[2]) <= 12 and 1 <= int(iso[3]) <= 31 else None
    numeric = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", value)
    if numeric:
        a, b, year = int(numeric[1]), int(numeric[2]), numeric[3]
        if a == b <= 12 or (a > 12 >= b):
            return f"{year}-{b:02d}-{a:02d}"
        return f"{year}-{a:02d}-{b:02d}" if b > 12 >= a else None
    month = re.search(r"[A-Za-z]{3,}", re.sub(r"\d+(st|nd|rd|th)|\bof\b", lambda m: re.sub(r"\D", "", m[0]), value))
    year_match = re.search(r"\b\d{4}\b", value)
    number = next((n for name, n in _MONTHS.items() if month and name.startswith(month[0].lower()[:3])), None)
    if not number or not year_match:
        return None
    day = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\b", value)
    return f"{year_match[0]}-{number:02d}" + (f"-{int(day[1]):02d}" if day else "")


def normalize_money(text: str) -> str | None:
    """Only when the currency is unambiguous: '$' and 'Rs' are used by several countries."""
    code = re.search(r"USD|EUR|GBP|PKR|INR|AED|SAR|CNY|JPY|CAD|AUD|CHF|€", text)
    amount = re.search(_NUM, text)
    if not code or not amount:
        return None
    value = float(amount[0].replace(",", ""))
    for word, factor in {
        "thousand": 1e3,
        "million": 1e6,
        "billion": 1e9,
        "trillion": 1e12,
        "lakh": 1e5,
        "crore": 1e7,
    }.items():
        if word in text:
            value *= factor
    return f"{'EUR' if code[0] == '€' else code[0]} {value:.2f}".removesuffix(".00")


def find_entities(text: str) -> list[Found]:
    """Non-overlapping entities; earlier patterns win."""
    found: list[Found] = []
    taken: list[tuple[int, int]] = []
    for kind, pattern in PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span()
            name = match.group()
            if kind in ("organization", "law"):
                lead = _LEADING.match(name)
                if lead:
                    start += lead.end()
                    name = name[lead.end() :]
                name = _TRAILING.sub("", name)
                if " " not in name or name.casefold() in _GENERIC or not name[0].isupper():
                    continue
            elif kind == "url":
                name = name.rstrip(".,;:")
            end = start + len(name)
            if any(s < end and start < e for s, e in taken):
                continue
            taken.append((start, end))
            normalized = {"date": normalize_date, "money": normalize_money}.get(kind, lambda _: None)(name)
            found.append(Found(kind, squash(name), start, end, normalized))
    return sorted(found, key=lambda f: f.start)


def find_acronyms(text: str) -> list[tuple[str, str]]:
    """Pairs such as ('Business Registry', 'BR') where the initials really match."""
    pairs = []
    for match in _ACRONYM.finditer(text):
        tokens, short = match.group(1).split(), match.group(2)
        for start in range(len(tokens)):
            initials = "".join(t[0] for t in tokens[start:] if t[0].isupper())
            if tokens[start][0].isupper() and initials == short.replace("&", ""):
                pairs.append((" ".join(tokens[start:]), short))
                break
    return pairs


@dataclass
class EntityIndex:
    """Collects mentions and assigns identifiers in order of first appearance."""

    entities: dict[tuple[str, str], Entity] = field(default_factory=dict)
    aliases: dict[str, tuple[str, str]] = field(default_factory=dict)

    def learn_acronyms(self, texts: Iterable[str]) -> None:
        for text in texts:
            for full, short in find_acronyms(text):
                kind = "organization" if re.search(_ORG_WORD, full) else "acronym"
                self.aliases.setdefault(short, (kind, full))
        self._alias_pattern = (
            re.compile(r"\b(" + "|".join(sorted(map(re.escape, self.aliases), key=len, reverse=True)) + r")\b")
            if self.aliases
            else None
        )

    def add(
        self,
        kind: str,
        name: str,
        page: int,
        chunk_id: str,
        normalized: str | None = None,
        alias: str | None = None,
        count: bool = True,
    ) -> str:
        key = (kind, (normalized or name).casefold())
        entity = self.entities.get(key)
        if entity is None:
            entity = Entity(
                id=f"ent-{len(self.entities) + 1:05d}",
                type=kind,
                name=name,
                normalized=normalized,
                mention_count=1,
                mentions=[EntityMention(page=page, chunk_id=chunk_id)],
            )
            self.entities[key] = entity
        elif count:
            entity.mention_count += 1
            if (page, chunk_id) not in {(m.page, m.chunk_id) for m in entity.mentions}:
                entity.mentions.append(EntityMention(page=page, chunk_id=chunk_id))
        for other in (alias, name):
            if other and other != entity.name and other not in entity.aliases:
                entity.aliases.append(other)
        return entity.id

    def scan(self, text: str, page: int, chunk_id: str, count: bool = True) -> list[str]:
        """IDs of the entities in ``text``. ``count=False`` looks up text that was scanned before."""
        ids: list[str] = []
        spans: list[tuple[int, int]] = []
        for item in find_entities(text):
            spans.append((item.start, item.end))
            ids.append(self.add(item.type, item.name, page, chunk_id, item.normalized, count=count))
        if self._alias_pattern:
            for match in self._alias_pattern.finditer(text):
                if not any(s <= match.start() < e for s, e in spans):
                    kind, full = self.aliases[match.group()]
                    ids.append(self.add(kind, full, page, chunk_id, alias=match.group(), count=count))
        return list(dict.fromkeys(ids))

    _alias_pattern: re.Pattern[str] | None = None

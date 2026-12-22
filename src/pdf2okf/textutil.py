"""Small text helpers shared by every stage."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable

_WS = re.compile(r"\s+")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b\u200e\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
_LOOSE = re.compile(r"[\s\u00ad\u2010-\u2015\u2212\-]+")
_ABBREVIATIONS = (
    "mr",
    "mrs",
    "ms",
    "dr",
    "prof",
    "sr",
    "jr",
    "st",
    "no",
    "nos",
    "art",
    "arts",
    "sec",
    "secs",
    "fig",
    "figs",
    "eq",
    "ref",
    "refs",
    "vol",
    "vs",
    "etc",
    "e.g",
    "i.e",
    "cf",
    "al",
    "inc",
    "ltd",
    "co",
    "corp",
    "pvt",
    "dept",
    "approx",
    "p",
    "pp",
    "para",
    "paras",
    "cl",
    "ch",
    "rs",
    "u.s",
    "u.k",
    "a.m",
    "p.m",
)
# A sentence ends at . ! ? (plus closing quotes or brackets) before whitespace and a plausible opener,
# or directly after CJK / Arabic / Devanagari terminators.
_BOUNDARY = re.compile(
    r"(?<=[.!?])[\"'”’)\]]*\s+(?=[\"'“‘(\[]?[A-Z0-9\u00c0-\u00de\u0400-\u042f])|(?<=[。！？])|(?<=[؟۔।])\s*"
)
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]")


def clean(text: str) -> str:
    """Drop control and bidi-override characters, which can hide text from a human reader."""
    return _CONTROL.sub("", text)


def squash(text: str) -> str:
    return _WS.sub(" ", clean(text)).strip()


def loose(text: str) -> str:
    """Comparison form for quotes: NFKC, case-folded, without whitespace or hyphens."""
    return _LOOSE.sub("", unicodedata.normalize("NFKC", clean(text))).casefold()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def join_lines(lines: Iterable[str]) -> str:
    """Join wrapped lines, undoing end-of-line hyphenation of ordinary words."""
    out = ""
    for raw in lines:
        line = squash(raw)
        if not line:
            continue
        if not out:
            out = line
        elif out.endswith("\u00ad") or (re.search(r"[a-z\u00df-\u00ff]-$", out) and line[0].islower()):
            out = out[:-1] + line
        elif CJK.match(out[-1]) and CJK.match(line[0]):
            out += line
        else:
            out += " " + line
    return out.replace("\u00ad", "")


def split_sentences(text: str) -> list[str]:
    parts: list[str] = []
    start = 0
    for match in _BOUNDARY.finditer(text):
        head = text[start : match.end()].strip()
        if not head:
            continue
        last = re.search(r"(\S+)[.]$", head)
        if last:
            word = last.group(1).lstrip("(\"'“‘[").casefold()
            if word in _ABBREVIATIONS or re.fullmatch(r"[a-z]|\d{1,3}|[ivx]+", word):
                continue
        parts.append(head)
        start = match.end()
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())


def is_garbled(text: str) -> bool:
    """True when a text layer exists but its characters are not real text (broken font maps)."""
    visible = [c for c in text if not c.isspace()]
    if len(visible) < 20:
        return False
    bad = sum(1 for c in visible if c == "\ufffd" or unicodedata.category(c) in ("Co", "Cn", "Cc"))
    return bad / len(visible) > 0.2

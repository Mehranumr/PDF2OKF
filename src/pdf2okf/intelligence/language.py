"""Dominant language from script and function words. Offline, no model."""

from __future__ import annotations

import re
from collections import Counter

from ..textutil import words

_STOPWORDS = {
    "en": "the of and to in is that for it with as are this be by on or not from which",
    "fr": "le la les des et est une dans que qui pour sur pas par avec sont du au aux ce",
    "de": "der die das und ist nicht mit den von zu ein eine auf für im dem des sich werden oder",
    "es": "el los las que una para con por del es se su al como más pero sus está son y",
    "pt": "os uma para com não por mais dos como mas ao das tem à seu sua ou ser são e",
    "it": "il che di per una non sono con del della si le dei da gli alla nel come anche e",
    "nl": "de het een van en is dat op te zijn met voor niet aan er om ook als bij door",
    "tr": "ve bir bu için ile da de olarak olan daha çok gibi kadar sonra ne ise veya en her ki",
    "id": "yang dan di dengan untuk dari pada ini itu tidak dalam adalah akan oleh atau ke juga",
}
_STOP_SETS = {code: set(text.split()) for code, text in _STOPWORDS.items()}
_SCRIPTS = (
    ("ja", re.compile(r"[\u3040-\u30ff]")),
    ("ko", re.compile(r"[\uac00-\ud7af]")),
    ("zh", re.compile(r"[\u4e00-\u9fff]")),
    ("ar", re.compile(r"[\u0600-\u06ff\ufb50-\ufdff\ufe70-\ufefc]")),
    ("hi", re.compile(r"[\u0900-\u097f]")),
    ("bn", re.compile(r"[\u0980-\u09ff]")),
    ("ru", re.compile(r"[\u0400-\u04ff]")),
    ("el", re.compile(r"[\u0370-\u03ff]")),
    ("he", re.compile(r"[\u0590-\u05ff]")),
    ("th", re.compile(r"[\u0e00-\u0e7f]")),
)


def detect(text: str) -> str:
    sample = text[:20_000]
    letters = sum(c.isalpha() for c in sample)
    if letters < 10:
        return "und"
    for code, pattern in _SCRIPTS:
        # Japanese mixes kana with many kanji, so a small share of kana decides.
        if len(pattern.findall(sample)) / letters > (0.1 if code == "ja" else 0.4):
            if code == "ar":
                if re.search(r"[ٹڈڑںے]", sample):
                    return "ur"
                return "fa" if re.search(r"[پچژگ]", sample) else "ar"
            if code == "ru" and re.search(r"[іїєґ]", sample):
                return "uk"
            return code
    tokens = words(sample)
    scores = Counter({code: sum(t in stop for t in tokens) for code, stop in _STOP_SETS.items()})
    (best, hits), (_, second) = scores.most_common(2)
    return best if hits >= 2 and hits / len(tokens) > 0.06 and hits > second else "und"


def detect_pages(texts: list[str]) -> tuple[str, dict[str, float]]:
    """The dominant language and the share of pages in each language."""
    found = Counter(code for t in texts if (code := detect(t)) != "und")
    if not found:
        return detect(" ".join(texts)), {}
    total = sum(found.values())
    return found.most_common(1)[0][0], {code: round(n / total, 3) for code, n in found.most_common()}

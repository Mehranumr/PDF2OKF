"""Token counting. Estimates are always labelled as estimates."""

from __future__ import annotations

import math
import re
from functools import lru_cache
from typing import Any, Protocol

from .errors import InputError, MissingDependencyError
from .models import TokenizerInfo
from .textutil import CJK

_PIECES = re.compile(r"[^\W\d_]+|\d+|\s+|(?:[^\w\s]|_)+")


class Tokenizer(Protocol):
    info: TokenizerInfo

    def count(self, text: str) -> int: ...


class HeuristicTokenizer:
    """Offline estimate modelled on common BPE vocabularies.

    Latin words up to nine letters are one token and longer ones a little more; digits and punctuation
    group in threes; CJK is three tokens per four characters; other scripts one per 3.5 to 6 letters.
    It was within 20% of OpenAI's o200k_base on English, German, Russian, Urdu, Chinese, JSON and code.
    """

    info = TokenizerInfo(
        name="heuristic-v1",
        exact=False,
        note="Offline estimate. Real counts depend on the model; use it for comparison, not billing.",
    )

    def count(self, text: str) -> int:
        total = 0.0
        for match in _PIECES.finditer(text):
            piece = match.group()
            if piece.isspace():
                total += "\n" in piece
            elif not piece[0].isalpha():
                total += math.ceil(len(piece) / 3)
            elif piece[0] < "\u0250":  # Latin
                total += 1 if len(piece) <= 9 else 1 + math.ceil((len(piece) - 9) / 6)
            elif CJK.match(piece):
                total += 0.75 * len(piece)
            else:
                total += max(1.0, len(piece) / (6 if "\u0400" <= piece[0] < "\u0530" else 3.5))
        return math.ceil(total)


class TiktokenTokenizer:
    def __init__(self, encoding: str) -> None:
        try:
            import tiktoken
        except ImportError as exc:
            raise MissingDependencyError("The tiktoken tokenizer", "tiktoken") from exc
        try:
            self._encoding: Any = tiktoken.get_encoding(encoding)
        except ValueError as exc:
            raise InputError(f"Unknown tiktoken encoding {encoding!r}.", hint="Try tiktoken:o200k_base.") from exc
        except Exception as exc:  # the vocabulary is downloaded on first use
            raise InputError(
                f"tiktoken could not load {encoding!r}: {exc}",
                hint="The first use needs network access; or use --tokenizer heuristic.",
            ) from exc
        self.info = TokenizerInfo(
            name=f"tiktoken:{encoding}",
            exact=True,
            note="Exact for OpenAI models using this encoding; an estimate for Claude and other models.",
        )

    def count(self, text: str) -> int:
        return len(self._encoding.encode(text, disallowed_special=()))


@lru_cache(maxsize=8)
def get_tokenizer(name: str = "heuristic") -> Tokenizer:
    if name in ("heuristic", HeuristicTokenizer.info.name):
        return HeuristicTokenizer()
    if name.startswith("tiktoken"):
        return TiktokenTokenizer(name.partition(":")[2] or "o200k_base")
    raise InputError(f"Unknown tokenizer {name!r}.", hint="Use heuristic or tiktoken:<encoding>.")

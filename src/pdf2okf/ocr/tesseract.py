"""OCR through the Tesseract command-line program (no Python binding needed)."""

from __future__ import annotations

import csv
import io
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..errors import OcrError
from ..extraction.ir import Line

INSTALL_HINT = (
    "Install Tesseract (https://tesseract-ocr.github.io/tessdoc/Installation.html) and make sure it is "
    "on PATH, or set PDF2OKF_TESSERACT to the executable."
)
TIMEOUT_SECONDS = 180


@dataclass(slots=True)
class OcrResult:
    lines: list[Line]
    text: str
    confidence: float


def find_tesseract() -> str | None:
    configured = os.environ.get("PDF2OKF_TESSERACT")
    if configured:
        return configured if Path(configured).is_file() else None
    found = shutil.which("tesseract")
    if found:
        return found
    if sys.platform == "win32":
        for base in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            root = os.environ.get(base)
            for sub in ("Tesseract-OCR", "Programs/Tesseract-OCR"):
                candidate = Path(root, sub, "tesseract.exe") if root else None
                if candidate and candidate.is_file():
                    return str(candidate)
    return None


def _run(command: list[str], data: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(  # noqa: S603
            command,
            input=data,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
            stdin=None if data is not None else subprocess.DEVNULL,
            env={**os.environ, "OMP_THREAD_LIMIT": os.environ.get("OMP_THREAD_LIMIT", "2")},
        )
    except subprocess.TimeoutExpired as exc:
        raise OcrError(f"Tesseract took longer than {TIMEOUT_SECONDS} seconds on one page.") from exc
    except OSError as exc:
        raise OcrError(f"Tesseract could not be started: {exc}", hint=INSTALL_HINT) from exc


@lru_cache(maxsize=4)
def installed_languages(executable: str) -> frozenset[str]:
    result = _run([executable, "--list-langs"])
    text = (result.stdout + result.stderr).decode("utf-8", "replace")
    return frozenset(x.strip() for x in text.splitlines() if re.fullmatch(r"[\w/\-]+", x.strip()))


@lru_cache(maxsize=4)
def version(executable: str) -> str:
    result = _run([executable, "--version"])
    match = re.search(r"tesseract v?(\S+)", (result.stdout + result.stderr).decode("utf-8", "replace"))
    return match.group(1) if match else "unknown"


class TesseractOcr:
    def __init__(self, languages: str = "eng") -> None:
        if not re.fullmatch(r"[A-Za-z0-9_/]+(\+[A-Za-z0-9_/]+)*", languages):
            raise OcrError(f"Invalid OCR language list {languages!r}.", hint="Use codes such as eng or eng+urd.")
        executable = find_tesseract()
        if executable is None:
            raise OcrError("Tesseract was not found.", hint=INSTALL_HINT)
        missing = [x for x in languages.split("+") if x not in installed_languages(executable)]
        if missing:
            raise OcrError(
                f"Tesseract has no language data for: {', '.join(missing)}.",
                hint="Install the matching .traineddata files or choose another --ocr-lang.",
            )
        self.executable = executable
        self.languages = languages
        self.name = f"tesseract {version(executable)}"

    def recognize(self, png: bytes, dpi: int) -> OcrResult:
        result = _run(
            [
                self.executable,
                "stdin",
                "stdout",
                "-l",
                self.languages,
                "--dpi",
                str(dpi),
                "--psm",
                "3",
                "tsv",
            ],
            png,
        )
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", "replace").strip()[-300:]
            raise OcrError(f"Tesseract failed: {detail or 'no message'}")
        return parse_tsv(result.stdout.decode("utf-8", "replace"), scale=72.0 / dpi)


def parse_tsv(tsv: str, scale: float) -> OcrResult:
    """Group recognized words into lines, converting pixels to PDF points."""
    grouped: dict[tuple[int, int, int], list[dict[str, str]]] = {}
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        text = (row.get("text") or "").strip()
        if row.get("level") == "5" and text and float(row["conf"]) >= 0:
            key = (int(row["block_num"]), int(row["par_num"]), int(row["line_num"]))
            grouped.setdefault(key, []).append(row)
    lines: list[Line] = []
    weights = total = 0.0
    group_ids: dict[tuple[int, int], int] = {}
    for (block, par, _), items in sorted(grouped.items()):
        lefts = [int(w["left"]) for w in items]
        tops = [int(w["top"]) for w in items]
        rights = [int(w["left"]) + int(w["width"]) for w in items]
        bottoms = [int(w["top"]) + int(w["height"]) for w in items]
        text = " ".join(w["text"].strip() for w in items)
        for w in items:
            weights += len(w["text"])
            total += len(w["text"]) * float(w["conf"])
        height = (max(bottoms) - min(tops)) * scale
        lines.append(
            Line(
                text=text,
                bbox=(min(lefts) * scale, min(tops) * scale, max(rights) * scale, max(bottoms) * scale),
                size=round(height, 1),
                group=group_ids.setdefault((block, par), len(group_ids)),
            )
        )
    return OcrResult(lines, "\n".join(x.text for x in lines), round(total / weights / 100, 3) if weights else 0.0)

"""Intermediate representation passed from extraction to the later stages."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from ..models import PageStatus, RemovedLine

BBox = tuple[float, float, float, float]
BlockKind = Literal["title", "heading", "paragraph", "list_item", "table", "caption", "code"]


@dataclass(slots=True)
class Line:
    text: str
    bbox: BBox
    size: float
    bold: bool = False
    mono: bool = False
    rotated: bool = False  # vertical margin text or figure labels
    group: int = 0  # lines the PDF library placed in one block share a group

    @property
    def height(self) -> float:
        return max(self.bbox[3] - self.bbox[1], 1.0)


@dataclass(slots=True)
class TableData:
    header: list[str]
    rows: list[list[str]]
    bbox: BBox
    caption: str | None = None


@dataclass(slots=True)
class Block:
    kind: BlockKind
    text: str
    page: int
    level: int = 0
    number: str | None = None
    table: TableData | None = None
    size: float = 0.0
    bold: bool = False


@dataclass(slots=True)
class PageData:
    page: int
    status: PageStatus
    width: float = 0.0
    height: float = 0.0
    lines: list[Line] = field(default_factory=list)
    tables: list[TableData] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    raw_text: str = ""
    ocr_confidence: float | None = None
    error: str | None = None


@dataclass(slots=True)
class ExtractedDocument:
    pages: list[PageData]
    engine: str
    engine_version: str
    title: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)
    toc: list[tuple[int, str, int]] = field(default_factory=list)
    running_lines: list[RemovedLine] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ocr_engine: str | None = None

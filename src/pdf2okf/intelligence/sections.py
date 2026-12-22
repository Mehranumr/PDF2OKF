"""Section tree built from heading blocks."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..extraction.ir import Block, ExtractedDocument
from ..textutil import join_lines, squash

_OPEN_KINDS = ("paragraph", "list_item")
_TERMINATORS = (".", "!", "?", ":", ";", "。", "۔", "؟", "।")


@dataclass(slots=True)
class Passage:
    """A block that may continue on the next page. ``parts`` keeps the text of each page."""

    block: Block
    parts: list[tuple[int, str]]
    text: str
    boundaries: list[int] = field(default_factory=list)  # offsets in ``text`` where a new page starts

    @property
    def page_end(self) -> int:
        return self.parts[-1][0]

    def quotes(self, start: int, end: int) -> list[tuple[int, str]]:
        """Split ``text[start:end]`` by source page."""
        edges = [0, *self.boundaries, len(self.text)]
        result = []
        for (page, _), low, high in zip(self.parts, edges, edges[1:], strict=False):
            piece = self.text[max(start, low) : min(end, high)].strip()
            if max(start, low) < min(end, high) and piece:
                result.append((page, piece))
        return result


@dataclass(slots=True)
class Section:
    id: str
    title: str
    level: int
    number: str | None
    path: list[str]
    parent: Section | None
    page_start: int
    page_end: int
    passages: list[Passage] = field(default_factory=list)
    children: list[Section] = field(default_factory=list)


def _append(section: Section, block: Block) -> None:
    text = block.text
    previous = section.passages[-1] if section.passages else None
    section.page_end = max(section.page_end, block.page)
    if (
        previous
        and block.kind == "paragraph"
        and previous.block.kind in _OPEN_KINDS
        and block.page == previous.page_end + 1
        and not previous.text.endswith(_TERMINATORS)
        and (text[:1].islower() or text[:1] in "(,")
    ):
        joined = join_lines([previous.text, text])
        previous.boundaries.append(len(joined) - len(text))
        previous.text = joined
        previous.parts.append((block.page, text))
        return
    section.passages.append(Passage(block, [(block.page, text)], text))


def build_sections(document: ExtractedDocument) -> list[Section]:
    """All sections in reading order; each holds only its own passages, not its children's."""
    blocks = [b for p in document.pages for b in p.blocks if b.kind != "title"]
    has_headings = any(b.kind == "heading" for b in blocks)
    sections: list[Section] = []
    stack: list[Section] = []

    def add(title: str, level: int, number: str | None, page: int) -> Section:
        while stack and stack[-1].level >= level:
            stack.pop()
        parent = stack[-1] if stack else None
        path = [*(parent.path if parent else []), title]
        section = Section(f"sec-{len(sections) + 1:04d}", title, level, number, path, parent, page, page)
        if parent:
            parent.children.append(section)
        sections.append(section)
        stack.append(section)
        return section

    for block in blocks:
        if block.kind == "heading":
            add(squash(block.text), max(block.level, 1), block.number, block.page)
            continue
        if not stack:
            add("Front matter" if has_headings else "Document", 1, None, block.page)
        _append(stack[-1], block)
    if not sections:  # only a title was found
        page = next(p.page for p in document.pages if p.blocks)
        section = add("Document", 1, None, page)
        for block in document.pages[page - 1].blocks:
            _append(section, block)
    for section in reversed(sections):
        if section.parent:
            section.parent.page_end = max(section.parent.page_end, section.page_end)
    return sections

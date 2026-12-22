"""Layout recognition: reading order, running headers, headings, lists and paragraphs."""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from ..models import RemovedLine
from ..textutil import join_lines, loose, squash
from .ir import Block, BlockKind, ExtractedDocument, Line, PageData, TableData

_BULLET = re.compile(r"^[•▪◦‣●○■□➢✓·\-–*]\s+")
_ENUM = re.compile(r"^(\(?(?:\d{1,3}|[a-zA-Z]|[ivxIVX]{1,5})[.)])\s+")
_NUMBERED = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){0,5})[.)]?\s+(?=\S)")
_KEYWORD = re.compile(
    r"^(chapter|part|article|section|schedule|annex(?:ure)?|appendix)\s+([\dIVXLC]+(?:\.\d+)*|[A-Z])\b[.:]?",
    re.I,
)
_CAPTION = re.compile(r"^(table|figure|fig\.)\s+[\dA-Z]+(?:[.\-]\d+)*\s*[.:\-–—]?\s*", re.I)
_TOC_LINE = re.compile(r"(?:\.\s?){4,}\s*\d+\s*$")
_PAGE_NUMBER = re.compile(r"^[-–—\s]*(?:page\s+)?#(?:\s*(?:of|/)\s*\d+)?[-–—\s]*$")
_END = (".", "!", "?", ":", ";", "。", "۔", "؟", "।")


def _in_table(line: Line, tables: list[TableData]) -> bool:
    x, y = (line.bbox[0] + line.bbox[2]) / 2, (line.bbox[1] + line.bbox[3]) / 2
    return any(t.bbox[0] <= x <= t.bbox[2] and t.bbox[1] <= y <= t.bbox[3] for t in tables)


# --- running headers and footers ----------------------------------------------------------------


def running_key(text: str, page: int) -> str:
    return re.sub(rf"\b{page}\b", "#", squash(text).casefold())


def remove_running_lines(pages: list[PageData]) -> list[RemovedLine]:
    """Drop lines repeated in the page margins, such as page numbers and letterheads."""
    readable = [p for p in pages if p.lines and p.height]
    if not readable:
        return []
    seen: dict[tuple[str, str], list[tuple[PageData, Line]]] = defaultdict(list)
    for page in readable:
        for line in page.lines:
            middle = (line.bbox[1] + line.bbox[3]) / 2 / page.height
            position = "header" if middle < 0.1 else "footer" if middle > 0.9 else None
            if position and len(line.text) < 160:
                # Only page numbers may vary: "Page 3 of 9" repeats, "Fee: 500" and "Fee: 700" do not.
                key = running_key(line.text, page.page)
                seen[(position, key)].append((page, line))
    needed = max(2, min(len(readable), max(3, round(len(readable) * 0.4))))
    removed: list[RemovedLine] = []
    for (position, key), hits in seen.items():
        numbers = sorted({p.page for p, _ in hits})
        if len(numbers) < needed and not _PAGE_NUMBER.match(key):
            continue
        for page, line in hits:
            page.lines.remove(line)
        removed.append(
            RemovedLine(
                text=squash(hits[0][1].text),
                pages=numbers,
                position="header" if position == "header" else "footer",
            )
        )
    return removed


# --- reading order ------------------------------------------------------------------------------


def order_groups(groups: list[list[Line]], width: float) -> list[list[Line]]:
    """Top to bottom, except that two-column regions are read column by column."""

    def box(g: list[Line]) -> tuple[float, float, float, float]:
        return (
            min(x.bbox[0] for x in g),
            min(x.bbox[1] for x in g),
            max(x.bbox[2] for x in g),
            max(x.bbox[3] for x in g),
        )

    boxes = [(box(g), g) for g in groups]
    boxes.sort(key=lambda item: (round(item[0][1] / 3), item[0][0]))
    middle = width / 2
    left = [b for b in boxes if b[0][2] <= middle + width * 0.02]
    right = [b for b in boxes if b[0][0] >= middle - width * 0.02]
    left_lines, right_lines = sum(len(b[1]) for b in left), sum(len(b[1]) for b in right)

    # Real columns hold running text on both sides; short right-hand fragments are form fields.
    def prose(side: list[tuple[tuple[float, float, float, float], list[Line]]]) -> bool:
        lines = [x for _, g in side for x in g]
        return bool(lines) and sum(x.bbox[2] - x.bbox[0] for x in lines) / len(lines) > width * 0.25

    if min(left_lines, right_lines) < 4 or not (prose(left) and prose(right)):
        return [g for _, g in boxes]
    ordered: list[list[Line]] = []
    pending_left: list[list[Line]] = []
    pending_right: list[list[Line]] = []
    for item in boxes:
        if item in left:
            pending_left.append(item[1])
        elif item in right:
            pending_right.append(item[1])
        else:  # full-width content ends the columns above it
            ordered += [*pending_left, *pending_right, item[1]]
            pending_left, pending_right = [], []
    return ordered + pending_left + pending_right


# --- headings -----------------------------------------------------------------------------------


def _body_size(pages: list[PageData], status: str) -> float:
    sizes: Counter[float] = Counter()
    for page in pages:
        if page.status == status:
            for line in page.lines:
                sizes[line.size] += len(line.text)
    if not sizes:
        return 0.0
    if status == "ocr":  # measured heights are noisy, so use the median
        expanded = sorted(sizes.elements())
        return expanded[len(expanded) // 2]
    return sizes.most_common(1)[0][0]


def heading_number(text: str) -> tuple[str | None, int]:
    """The section number and its depth: '2.1 Scope' gives ('2.1', 2)."""
    keyword = _KEYWORD.match(text)
    if keyword:
        return f"{keyword.group(1).title()} {keyword.group(2)}", 1
    numbered = _NUMBERED.match(text)
    if numbered:
        return numbered.group(1), numbered.group(1).count(".") + 1
    return None, 0


class HeadingRules:
    def __init__(self, document: ExtractedDocument) -> None:
        self.body = {s: _body_size(document.pages, s) for s in ("ok", "ocr")}
        self.toc = {(loose(title), page): level for level, title, page in document.toc}

    def is_heading(self, line: Line, page: PageData) -> bool:
        text, body = line.text, self.body.get(page.status, 0.0)
        letters = sum(c.isalpha() for c in text)
        if not body or len(text) > 180 or letters < 2 or _TOC_LINE.search(text) or line.mono or line.rotated:
            return False
        if (loose(text), page.page) in self.toc:
            return True
        if _BULLET.match(text) or _CAPTION.match(text):
            return False
        number, _ = heading_number(text)
        ends_like_prose = text.endswith((".", ";", ",", "。")) and not (number and len(text) < 60)
        if page.status == "ocr":
            if ends_like_prose or len(text) > 90:
                return False
            title_like = text.isupper() or line.size >= body * 1.35
            return title_like or bool(number and "." in number and text[-1].isalpha() and len(text) < 60)
        if line.size >= body * 1.12:
            return not (ends_like_prose and len(text) > 90)
        if line.bold and line.size >= body * 0.98:
            return not ends_like_prose and not text.endswith(":") and len(text) <= 120
        return bool(_KEYWORD.match(text)) and text.isupper() and len(text) < 80


def _assign_levels(blocks: list[Block], toc: dict[tuple[str, int], int]) -> None:
    headings = [b for b in blocks if b.kind == "heading"]
    if not headings:
        return
    keyword_above = any(b.number and not b.number[0].isdigit() for b in headings)
    by_style: dict[tuple[float, bool], Counter[int]] = defaultdict(Counter)
    for block in headings:
        number, depth = heading_number(block.text)
        if (loose(block.text), block.page) in toc:
            block.level = toc[(loose(block.text), block.page)]
        elif number:
            block.level = depth + (1 if keyword_above and number[0].isdigit() else 0)
        if block.level:
            by_style[(block.size, block.bold)][block.level] += 1
    styles = sorted({(b.size, b.bold) for b in headings}, reverse=True)
    for block in headings:
        if not block.level:
            style = (block.size, block.bold)
            block.level = by_style[style].most_common(1)[0][0] if style in by_style else styles.index(style) + 1
    # No gaps: a level 3 heading directly under level 1 becomes level 2.
    stack: list[int] = []
    for block in headings:
        while stack and stack[-1] >= block.level:
            stack.pop()
        stack.append(block.level)
        block.level = min(len(stack), 6)


# --- blocks ------------------------------------------------------------------------------------


def _marker(text: str) -> bool:
    return bool(_BULLET.match(text) or _ENUM.match(text))


def _build_page_blocks(page: PageData, rules: HeadingRules) -> list[Block]:
    lines = [x for x in page.lines if not _in_table(x, page.tables)]
    grouped: dict[int, list[Line]] = {}
    for line in lines:
        grouped.setdefault(line.group, []).append(line)
    for i, table in enumerate(page.tables):
        grouped[-1 - i] = [Line("", table.bbox, 0.0, group=-1 - i)]
    result: list[Block] = []
    current: list[Line] = []
    kind: BlockKind = "paragraph"
    new: BlockKind

    def flush() -> None:
        if current:
            mono = kind == "code"
            text = "\n".join(x.text for x in current) if mono else join_lines(x.text for x in current)
            # Large print can also be a notice: whole sentences are not a heading.
            prose = kind == "heading" and text.endswith(".") and len(text) > 90 and not heading_number(text)[0]
            if text:
                result.append(
                    Block(
                        "paragraph" if prose else kind,
                        text,
                        page.page,
                        size=current[0].size,
                        bold=current[0].bold,
                        number=heading_number(text)[0] if kind == "heading" and not prose else None,
                    )
                )
            current.clear()

    upright = [g for g in grouped.values() if not g[0].rotated]
    rotated = [g for g in grouped.values() if g[0].rotated]
    # Rotated text goes first: at the end it would cut a sentence that runs on to the next page.
    for group in [*rotated, *order_groups(upright, page.width)]:
        if group[0].group < 0:
            flush()
            table = page.tables[-1 - group[0].group]
            result.append(Block("table", "", page.page, table=table))
            continue
        for line in group:
            text = line.text
            if rules.is_heading(line, page):
                new = "heading"
            elif _CAPTION.match(text) and len(text) < 200:
                new = "caption"
            elif line.mono:
                new = "code"
            elif _marker(text):
                new = "list_item"
            else:
                new = "paragraph"
            last = current[-1] if current else None
            joins = False
            if last is not None:
                gap = line.bbox[1] - last.bbox[3]
                height = max(line.height, last.height)
                near = -height * 1.5 < gap < height * 0.75 and line.rotated == last.rotated
                same_group = line.group == last.group
                if new == "heading":
                    joins = (
                        kind == "heading"
                        and near
                        and line.size == last.size
                        and line.bold == last.bold
                        and not heading_number(text)[0]
                        and (loose(last.text), page.page) not in rules.toc
                    )
                elif new == "code":
                    joins = kind == "code" and near
                elif new == "paragraph" and kind in ("paragraph", "list_item", "caption"):
                    continues = not last.text.rstrip().endswith(_END) and (text[0].islower() or text[0] in "(,")
                    joins = near and (same_group or (continues and line.size == last.size))
            if not joins:
                flush()
                kind = new
            current.append(line)
    flush()
    return result


def _attach_captions(blocks: list[Block]) -> list[Block]:
    used: set[int] = set()
    for i, block in enumerate(blocks):
        if block.kind != "table" or block.table is None:
            continue
        for j in (i - 1, i + 1):
            if (
                0 <= j < len(blocks)
                and j not in used
                and blocks[j].kind == "caption"
                and blocks[j].text.lower().startswith("table")
                and 0 <= block.page - blocks[j].page <= 1
            ):
                block.table.caption = blocks[j].text
                used.add(j)
                break
    kept = [b for i, b in enumerate(blocks) if i not in used]
    for block in kept:
        if block.kind == "caption":
            block.kind = "paragraph"
    return kept


def finish_blocks(document: ExtractedDocument) -> list[Block]:
    """Attach captions across the whole document, since a table may start on the next page."""
    kept = _attach_captions([b for p in document.pages for b in p.blocks])
    by_page: dict[int, list[Block]] = defaultdict(list)
    for block in kept:
        by_page[block.page].append(block)
    for page in document.pages:
        page.blocks = by_page[page.page]
        page.lines = []
    return kept


def _usable_title(value: str) -> bool:
    text = squash(value)
    junk = re.search(r"\.(docx?|pdf|indd|xlsx?|pptx?|tex)$|^(untitled|microsoft word|document\d*$)", text, re.I)
    return len(text) > 3 and not junk


def _find_title(blocks: list[Block], metadata: dict[str, str]) -> str | None:
    first = [b for b in blocks if blocks and b.page == blocks[0].page]
    headings = [b for b in first if b.kind == "heading"]
    if headings:
        top = max(headings, key=lambda b: b.size)
        unnumbered = top.number is None
        larger_than_rest = all(b.size < top.size for b in blocks if b.kind == "heading" and b is not top)
        if unnumbered and (larger_than_rest or top is blocks[0]):
            top.kind = "title"
            return top.text
    meta = metadata.get("title", "")
    return squash(meta) if _usable_title(meta) else None


def build_layout(document: ExtractedDocument) -> None:
    """Fill ``blocks`` on every page and set the title and running lines on the document."""
    document.running_lines += remove_running_lines(document.pages)
    rules = HeadingRules(document)
    for page in document.pages:
        page.blocks = _build_page_blocks(page, rules)
    blocks = finish_blocks(document)
    document.title = _find_title(blocks, document.metadata)
    _assign_levels(blocks, rules.toc)

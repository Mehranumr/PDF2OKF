"""Markdown rendering. Document text is untrusted, so markup in it is neutralized."""

from __future__ import annotations

import itertools
import json
import re
from typing import Any

from ..chunking.semantic import table_markdown
from ..extraction.ir import TableData
from ..intelligence.sections import Passage, Section
from ..models import Manifest


def escape(text: str) -> str:
    """Stop document text from opening HTML, comments, headings, links or footnotes."""
    text = re.sub(r"<(?=[A-Za-z/!?])", "&lt;", text)
    text = re.sub(r"\](?=\()", r"]\\", text)
    text = re.sub(r"\[(?=\^)", r"\\[", text)
    text = re.sub(r"(?m)^(\s*)(?=\[[^\]\n]+\]:)", r"\1\\", text)
    return re.sub(r"(?m)^(\s*)(#{1,6}\s|---\s*$|===+\s*$|```|~~~)", r"\1\\\2", text)


def label(text: str) -> str:
    """Text for use between the brackets of a link."""
    return re.sub(r"(?<!\\)([\[\]])", r"\\\1", escape(" ".join(text.split())))


def frontmatter(values: dict[str, Any]) -> str:
    """JSON values are valid YAML, which avoids quoting mistakes. Empty values are left out."""
    lines = []
    for key, value in values.items():
        if value in (None, "", []):
            continue
        text = json.dumps(value, ensure_ascii=False)
        # YAML does not allow these characters unescaped. "<" is escaped so that the file holds no HTML;
        # the value that a YAML parser returns is unchanged.
        text = re.sub(r"[<\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff]", lambda m: f"\\u{ord(m.group()):04x}", text)
        lines.append(f"{key}: {text}")
    return "\n".join(["---", *lines, "---", ""])


def page_mark(page: int) -> str:
    return f"<!-- page {page} -->"


def table_markup(table: TableData, caption: str | None = None) -> str:
    clean = [[escape(c) for c in row] for row in [table.header, *table.rows]]
    return table_markdown(clean[0], clean[1:], escape(caption) if caption else None)


def passage_markdown(passage: Passage, table_id: str | None = None) -> str:
    block = passage.block
    if block.table is not None:
        return table_markup(block.table, block.table.caption or table_id)
    if block.kind == "code":
        fence = "`" * max(3, max((len(m) for m in re.findall(r"`+", block.text)), default=0) + 1)
        return f"{fence}\n{block.text}\n{fence}"
    if len(passage.parts) == 1:
        return escape(passage.text)
    edges = [0, *passage.boundaries, len(passage.text)]
    pieces = [passage.text[a:b].strip() for a, b in itertools.pairwise(edges)]
    text = escape(pieces[0])
    for (page, _), piece in zip(passage.parts[1:], pieces[1:], strict=True):
        text += f" {page_mark(page)} {escape(piece)}"
    return text


def section_body(section: Section, table_ids: dict[int, str], page: int | None) -> tuple[str, int | None]:
    """The section's own passages with a marker wherever the page changes."""
    out: list[str] = []
    previous_list = False
    for passage in section.passages:
        if passage.block.page != page:
            page = passage.block.page
            out.append(("\n" if out else "") + page_mark(page) + "\n")
            previous_list = False
        is_list = passage.block.kind == "list_item"
        separator = "" if not out else "\n" if is_list and previous_list else "\n\n"
        if out and out[-1].endswith("\n"):
            separator = ""
        out.append(separator + passage_markdown(passage, table_ids.get(id(passage.block))))
        page, previous_list = passage.page_end, is_list
    return "".join(out).strip(), page


def pages_label(start: int, end: int) -> str:
    return f"p. {start}" if start == end else f"pp. {start}-{end}"


def full_text_markdown(sections: list[Section], manifest: Manifest, table_ids: dict[int, str]) -> str:
    """The whole document in one file, for readers that want everything at once."""
    parts = [f"# {escape(manifest.title)}\n"]
    page: int | None = None
    for section in sections:
        if section.page_start != page:
            page = section.page_start
            parts.append(page_mark(page) + "\n")
        parts.append(f"{'#' * min(section.level + 1, 6)} {escape(section.title)}\n")
        body, page = section_body(section, table_ids, page)
        if body:
            parts.append(body + "\n")
    return "\n".join(parts)

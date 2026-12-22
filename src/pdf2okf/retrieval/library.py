"""Search across converted documents: SQLite FTS5, stored locally."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Generator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from ..compiler.package import MANIFEST_FILE, OkfPackage
from ..config import data_home
from ..errors import InputError, PackageError, Pdf2OkfError
from ..logs import get_logger
from ..models import Chunk
from ..textutil import CJK, squash, words

log = get_logger("library")
SearchMode = Literal["fulltext", "keyword", "semantic"]
SCHEMA_VERSION = 1
_SCHEMA = """
CREATE TABLE documents (
    document_id TEXT PRIMARY KEY, package TEXT NOT NULL, stamp TEXT NOT NULL, title TEXT NOT NULL,
    filename TEXT NOT NULL, document_type TEXT NOT NULL, language TEXT NOT NULL, page_count INTEGER NOT NULL,
    status TEXT NOT NULL, processed_at TEXT NOT NULL, sections INTEGER NOT NULL, facts INTEGER NOT NULL,
    raw_tokens INTEGER, compact_tokens INTEGER, tokenizer TEXT NOT NULL);
CREATE TABLE chunks (
    rowid INTEGER PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents ON DELETE CASCADE,
    chunk_id TEXT NOT NULL, section_id TEXT NOT NULL, section TEXT NOT NULL, page_start INTEGER NOT NULL,
    page_end INTEGER NOT NULL, kind TEXT NOT NULL, tokens INTEGER NOT NULL, text TEXT NOT NULL);
CREATE INDEX chunks_by_document ON chunks (document_id, chunk_id);
CREATE VIRTUAL TABLE search USING fts5 (
    text, section, title, tokenize = "porter unicode61 remove_diacritics 2");
CREATE TABLE history (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, source TEXT NOT NULL, package TEXT, document_id TEXT,
    outcome TEXT NOT NULL, seconds REAL NOT NULL, message TEXT);
"""


class SearchFilters(BaseModel):
    document: str | None = None  # ID, file name or part of the title
    section: str | None = None  # ID or part of the section path
    page: int | None = None
    page_to: int | None = None
    document_type: str | None = None
    language: str | None = None
    kind: str | None = None


class SearchHit(BaseModel):
    content: str
    document: str
    title: str
    document_id: str
    page_start: int
    page_end: int
    section: str
    section_id: str
    chunk_id: str
    score: float
    tokens: int
    source: str
    package: str


class SearchResponse(BaseModel):
    query: str
    mode: SearchMode
    match: Literal["all", "any", "similarity"]
    hits: list[SearchHit]
    documents_searched: int
    notes: list[str] = []


@dataclass(slots=True)
class DocumentRow:
    document_id: str
    package: str
    title: str
    filename: str
    document_type: str
    language: str
    page_count: int
    status: str
    processed_at: str
    sections: int
    facts: int
    raw_tokens: int | None
    compact_tokens: int | None
    tokenizer: str


def _spaced(text: str) -> str:
    """FTS5 has no CJK word breaking, so index those characters one by one."""
    return CJK.sub(lambda m: f" {m.group()} ", text)


def _terms(query: str) -> list[str]:
    """Quoted phrases and words, each quoted for FTS5 so that user input is never query syntax."""
    terms = []
    for phrase, word in re.findall(r'"([^"]+)"|(\S+)', query):
        tokens = words(_spaced(phrase or word))
        if tokens:
            terms.append('"' + " ".join(tokens) + '"')
    return terms


def _like(value: str) -> str:
    return "%" + re.sub(r"([\\%_])", r"\\\1", value) + "%"


def _stamp(package: Path) -> str:
    info = (package / MANIFEST_FILE).stat()
    return f"{info.st_mtime_ns}-{info.st_size}"


class Library:
    """The local index of packages. ``Library.memory()`` gives a throw-away one for a single package."""

    def __init__(self, database: Path | str | None = None) -> None:
        if database is None:
            database = data_home() / "library.db"
        if database != ":memory:":
            Path(database).parent.mkdir(parents=True, exist_ok=True)
        self.database = database
        try:
            self.db = sqlite3.connect(str(database), timeout=15)
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA foreign_keys = ON")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                with self.db:
                    self.db.executescript(f"BEGIN IMMEDIATE; {_SCHEMA} PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;")
            elif version != SCHEMA_VERSION:
                raise Pdf2OkfError(
                    f"The library {database} was made by another version of pdf2okf.",
                    hint="Move it away; it is rebuilt with: pdf2okf index <package.okf>",
                )
        except sqlite3.DatabaseError as exc:
            raise Pdf2OkfError(
                f"The library {database} cannot be used: {exc}",
                hint="Set PDF2OKF_HOME to another folder, or move the damaged file away.",
            ) from exc

    @classmethod
    def memory(cls, package: OkfPackage) -> Library:
        library = cls(":memory:")
        library.add(package)
        return library

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> Library:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # --- content -------------------------------------------------------------------------------

    def add(self, package: OkfPackage) -> None:
        """Add or replace a document."""
        manifest = package.manifest
        report = package.optimization
        sizes = {r.name: r.tokens for r in report.rows} if report else {}
        path = package.path.resolve()
        with self.db:
            self._delete(manifest.document_id)
            self.db.execute(
                "INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    manifest.document_id,
                    str(path),
                    _stamp(path),
                    manifest.title,
                    manifest.source.filename,
                    manifest.document_type,
                    manifest.language,
                    manifest.page_count,
                    manifest.status,
                    manifest.processed_at,
                    manifest.counts.sections,
                    manifest.counts.facts,
                    sizes.get("raw_text"),
                    sizes.get("compact.md"),
                    manifest.tokenizer.name,
                ),
            )
            for chunk in package.iter_chunks():
                if chunk.duplicate_of:
                    continue
                self._insert(manifest.document_id, manifest.title, chunk)

    def _insert(self, document_id: str, title: str, chunk: Chunk) -> None:
        section = " > ".join(chunk.section_path)
        cursor = self.db.execute(
            "INSERT INTO chunks (document_id, chunk_id, section_id, section, page_start, page_end, kind, tokens, text)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (
                document_id,
                chunk.id,
                chunk.section_id,
                section,
                chunk.page_start,
                chunk.page_end,
                chunk.kind,
                chunk.token_count,
                chunk.text,
            ),
        )
        self.db.execute(
            "INSERT INTO search (rowid, text, section, title) VALUES (?,?,?,?)",
            (cursor.lastrowid, _spaced(chunk.text), _spaced(section), _spaced(title)),
        )

    def _delete(self, document_id: str) -> int:
        self.db.execute(
            "DELETE FROM search WHERE rowid IN (SELECT rowid FROM chunks WHERE document_id = ?)",
            (document_id,),
        )
        return self.db.execute("DELETE FROM documents WHERE document_id = ?", (document_id,)).rowcount

    def remove(self, document: str) -> str:
        """Forget a document. Its bundle on disk is not touched."""
        row = self.find(document)
        with self.db:
            self._delete(row.document_id)
        return row.document_id

    def documents(self) -> list[DocumentRow]:
        columns = ", ".join(DocumentRow.__slots__)
        rows = self.db.execute(f"SELECT {columns} FROM documents ORDER BY processed_at DESC, title")
        return [DocumentRow(**dict(r)) for r in rows]

    def find(self, document: str) -> DocumentRow:
        """Look a document up by ID, file name or part of its title."""
        rows = self.documents()
        key = document.casefold()
        for test in (
            lambda r: r.document_id == key,
            lambda r: r.filename.casefold() == key,
            lambda r: r.title.casefold() == key,
            lambda r: key in r.title.casefold() or key in r.filename.casefold(),
        ):
            matches = [r for r in rows if test(r)]
            if len(matches) == 1:
                return matches[0]
            if matches:
                raise InputError(
                    f"{document!r} matches several documents.",
                    hint="Use an ID: " + ", ".join(f"{m.document_id} ({m.title})" for m in matches[:5]),
                )
        raise InputError(f"No document matches {document!r}.", hint="List them with: pdf2okf stats")

    def refresh(self) -> list[str]:
        """Re-index packages that changed on disk. Returns notes about ones that are gone."""
        notes = []
        for row in self.db.execute("SELECT document_id, package, stamp, title FROM documents").fetchall():
            path = Path(row["package"])
            try:
                if _stamp(path) != row["stamp"]:
                    package = OkfPackage(path)
                    if package.manifest.document_id != row["document_id"]:  # replaced by another document
                        with self.db:
                            self._delete(row["document_id"])
                    self.add(package)
            except (OSError, PackageError) as exc:
                log.debug("package unavailable", extra={"package": str(path), "error": str(exc)})
                notes.append(f"{row['title']}: the bundle is missing or damaged ({path}). Showing indexed text.")
        return notes

    # --- search --------------------------------------------------------------------------------

    def _conditions(self, filters: SearchFilters) -> tuple[list[str], list[Any]]:
        where: list[str] = []
        values: list[Any] = []
        if filters.document:
            where.append("c.document_id = ?")
            values.append(self.find(filters.document).document_id)
        if filters.section:
            if re.fullmatch(r"sec-\d{4,}", filters.section):
                where.append("c.section_id = ?")
                values.append(filters.section)
            else:
                where.append("c.section LIKE ? ESCAPE '\\'")
                values.append(_like(filters.section))
        if filters.page is not None:
            where.append("c.page_start <= ? AND c.page_end >= ?")
            values += [filters.page_to if filters.page_to is not None else filters.page, filters.page]
        for column, value in (
            ("d.document_type", filters.document_type),
            ("d.language", filters.language),
            ("c.kind", filters.kind),
        ):
            if value:
                where.append(f"{column} = ?")
                values.append(value)
        return where, values

    def _query(self, expression: str, filters: SearchFilters) -> Generator[sqlite3.Row, None, None]:
        where, values = self._conditions(filters)
        # The conditions are fixed strings with placeholders; user input only travels as values.
        sql = (
            "SELECT c.*, d.title, d.filename, d.package, -bm25(search, 1.0, 2.0, 0.5) AS raw FROM search "
            "JOIN chunks c ON c.rowid = search.rowid JOIN documents d ON d.document_id = c.document_id "
            "WHERE search MATCH ?"
            + "".join(f" AND {w}" for w in where)
            + " ORDER BY raw DESC, c.document_id, c.chunk_id"
        )
        yield from self.db.execute(sql, [expression, *values])

    def search(
        self, query: str, mode: SearchMode = "fulltext", filters: SearchFilters | None = None, limit: int = 5
    ) -> SearchResponse:
        """Best chunks first.

        ``fulltext`` matches word stems, first requiring all terms, then any. ``keyword`` requires
        every word exactly as typed. ``semantic`` compares meanings and needs the qdrant extra.
        """
        filters = filters or SearchFilters()
        if not 1 <= limit <= 100:
            raise InputError("The number of results must be between 1 and 100.")
        notes = self.refresh() if self.database != ":memory:" else []
        total = self.db.execute("SELECT count(*) FROM documents").fetchone()[0]
        if not total:
            raise InputError("No documents have been converted yet.", hint="Start with: pdf2okf convert <file.pdf>")
        if mode == "semantic":
            from .semantic import semantic_search

            return semantic_search(self, query, filters, limit, notes, total)
        terms = _terms(query)
        if not terms:
            raise InputError("The query has no searchable words.")
        match: Literal["all", "any"] = "all"
        rows = self._collect(" AND ".join(terms), filters, limit, query if mode == "keyword" else None)
        if not rows and mode == "fulltext" and len(terms) > 1:
            match = "any"
            rows = self._collect(" OR ".join(terms), filters, limit, None)
            if rows:
                notes.append("No passage has all the words; showing passages with some of them.")
        best = max((r["raw"] for r in rows), default=0.0) or 1.0
        return SearchResponse(
            query=query,
            mode=mode,
            match=match,
            documents_searched=total,
            notes=notes,
            hits=[self.hit(r, r["raw"] / best) for r in rows],
        )

    def _collect(self, expression: str, filters: SearchFilters, limit: int, exact: str | None) -> list[sqlite3.Row]:
        wanted = set(words(_spaced(exact))) if exact else set()
        rows: list[sqlite3.Row] = []
        with closing(self._query(expression, filters)) as found:
            for row in found:
                if wanted and not wanted <= set(words(_spaced(f"{row['text']} {row['section']} {row['title']}"))):
                    continue
                rows.append(row)
                if len(rows) == limit:
                    break
        return rows

    @staticmethod
    def hit(row: sqlite3.Row, score: float) -> SearchHit:
        return SearchHit(
            content=row["text"],
            document=row["filename"],
            title=row["title"],
            document_id=row["document_id"],
            page_start=row["page_start"],
            page_end=row["page_end"],
            section=row["section"],
            section_id=row["section_id"],
            chunk_id=row["chunk_id"],
            score=round(score, 3),
            tokens=row["tokens"],
            package=row["package"],
            source=f"okf://{row['document_id']}/{row['chunk_id']}#page={row['page_start']}",
        )

    # --- history -------------------------------------------------------------------------------

    def record(
        self,
        at: str,
        source: str,
        outcome: str,
        seconds: float,
        package: str | None = None,
        document_id: str | None = None,
        message: str | None = None,
    ) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO history (at, source, package, document_id, outcome, seconds, message) VALUES (?,?,?,?,?,?,?)",
                (
                    at,
                    source,
                    package,
                    document_id,
                    outcome,
                    round(seconds, 2),
                    squash(message)[:500] if message else None,
                ),
            )

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute("SELECT * FROM history ORDER BY id DESC LIMIT ?", (limit,))]

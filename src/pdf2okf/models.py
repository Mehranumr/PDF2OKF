"""Pydantic models for the JSON files in ``.pdf2okf/``: search, verification and token data.

They are not part of the Open Knowledge Format bundle. ``schemas/pdf2okf-data.schema.json`` is
generated from this module (``python scripts/generate_schema.py``).

Unknown fields are accepted and kept, so a 1.0 reader can open 1.x data. Fields whose vocabulary
may grow in a minor version (fact kinds, entity types, relationship types, document types) are
plain strings; the known values are listed next to them.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

FACT_KINDS = (
    "definition",
    "requirement",
    "prohibition",
    "permission",
    "numeric",
    "date",
    "table_row",
    "statement",
)
ENTITY_TYPES = (
    "organization",
    "law",
    "standard",
    "date",
    "money",
    "percentage",
    "quantity",
    "email",
    "url",
    "phone",
    "term",
    "acronym",
    "person",
    "location",
    "other",
)
RELATIONSHIP_TYPES = ("references", "defines", "amends", "repeals", "supersedes", "implements", "co_occurs")
DOCUMENT_TYPES = (
    "technical",
    "legal",
    "policy",
    "research",
    "manual",
    "government",
    "business",
    "unknown",
)

Origin = Literal["extracted", "llm"]
"""``extracted``: copied from the document by rules. ``llm``: worded by a language model."""

PageStatus = Literal["ok", "ocr", "blank", "needs_ocr", "garbled", "failed"]
Confidence = Annotated[float, Field(ge=0.0, le=1.0)]
PageNumber = Annotated[int, Field(ge=1)]
Count = Annotated[int, Field(ge=0)]


class DataModel(BaseModel):
    model_config = ConfigDict(extra="allow")


# --- manifest.json -----------------------------------------------------------------------------


class SourceInfo(DataModel):
    filename: str
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    size_bytes: Count
    included: bool = Field(description="Whether references/source.pdf is part of the bundle.")
    metadata: dict[str, str] = Field(default_factory=dict, description="Untrusted PDF metadata.")


class EngineInfo(DataModel):
    name: str
    version: str
    ocr_engine: str | None = None
    ocr_languages: str | None = None
    pages_by_status: dict[str, int]


class LlmInfo(DataModel):
    provider: str
    model: str
    calls: Count
    failures: Count
    facts_accepted: Count
    facts_rejected: Count = Field(description="LLM facts dropped because their quote was not in the source.")


class TokenizerInfo(DataModel):
    name: str
    exact: bool = Field(description="False when counts are estimates.")
    note: str


class PackageCounts(DataModel):
    sections: Count
    chunks: Count
    tables: Count
    facts: Count
    entities: Count
    relationships: Count
    concepts: Count = Field(default=0, description="Concept files in the bundle.")


class FileRecord(DataModel):
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    size_bytes: Count


class Manifest(DataModel):
    format: Literal["pdf2okf-data"] = "pdf2okf-data"
    data_version: Annotated[str, Field(pattern=r"^\d+\.\d+\.\d+$")]
    okf_version: str = Field(description="Version of the Open Knowledge Format that the bundle follows.")
    generator: str
    document_id: Annotated[str, Field(pattern=r"^doc-[0-9a-f]{16}$")]
    title: str
    document_type: str = Field(description=f"Known values: {', '.join(DOCUMENT_TYPES)}")
    document_type_confidence: Confidence
    language: str = Field(description="ISO 639-1 code of the dominant language, or 'und'.")
    languages: dict[str, float] = Field(default_factory=dict, description="Share of pages per language.")
    page_count: Annotated[int, Field(ge=1)]
    source: SourceInfo
    extraction: EngineInfo
    processed_at: str
    status: Literal["complete", "partial"] = Field(
        description="partial: at least one page could not be read (see warnings)."
    )
    warnings: list[str] = Field(default_factory=list)
    counts: PackageCounts
    tokenizer: TokenizerInfo
    llm: LlmInfo | None = None
    files: dict[str, FileRecord] = Field(description="Checksum of every other file, as converted.")


# --- knowledge.json ----------------------------------------------------------------------------


class Evidence(DataModel):
    page: PageNumber
    quote: Annotated[str, Field(min_length=1)] = Field(
        description="Verbatim source text. For table rows, cells joined with ' | '."
    )


class Fact(DataModel):
    id: Annotated[str, Field(pattern=r"^fact-\d{5,}$")]
    kind: str = Field(description=f"Known values: {', '.join(FACT_KINDS)}")
    topic: str
    statement: Annotated[str, Field(min_length=1)]
    origin: Origin
    source_page: PageNumber
    section_id: str
    section: str
    chunk_id: str
    table_id: str | None = None
    confidence: Confidence = Field(
        description="Heuristic trust in extraction and classification, not in the claim's truth."
    )
    uncertain: bool = Field(default=False, description="The source itself hedges the statement.")
    evidence: Annotated[list[Evidence], Field(min_length=1)]
    entity_ids: list[str] = Field(default_factory=list)


class KnowledgeFile(DataModel):
    document_id: str
    facts: list[Fact]


# --- entities.json / relationships.json --------------------------------------------------------


class EntityMention(DataModel):
    page: PageNumber
    chunk_id: str


class Entity(DataModel):
    id: Annotated[str, Field(pattern=r"^ent-\d{5,}$")]
    type: str = Field(description=f"Known values: {', '.join(ENTITY_TYPES)}")
    name: Annotated[str, Field(min_length=1)]
    aliases: list[str] = Field(default_factory=list)
    normalized: str | None = Field(default=None, description="ISO date, or 'CUR amount' for money.")
    origin: Origin = "extracted"
    mention_count: Annotated[int, Field(ge=1)]
    mentions: list[EntityMention]


class EntitiesFile(DataModel):
    document_id: str
    entities: list[Entity]


class Relationship(DataModel):
    id: Annotated[str, Field(pattern=r"^rel-\d{5,}$")]
    type: str = Field(description=f"Known values: {', '.join(RELATIONSHIP_TYPES)}")
    source_id: str = Field(description="A section, table or entity ID.")
    target_id: str | None = Field(description="Null when the reference could not be resolved.")
    target_text: str = Field(description="The reference as written in the source.")
    origin: Origin = "extracted"
    confidence: Confidence
    evidence: Evidence

    @property
    def resolved(self) -> bool:
        return self.target_id is not None


class RelationshipsFile(DataModel):
    document_id: str
    relationships: list[Relationship]


# --- index.json --------------------------------------------------------------------------------


class PageRecord(DataModel):
    page: PageNumber
    status: PageStatus
    char_count: Count
    ocr_confidence: Confidence | None = None
    error: str | None = None
    section_ids: list[str] = Field(default_factory=list)
    chunk_ids: list[str] = Field(default_factory=list)


class SectionRecord(DataModel):
    id: Annotated[str, Field(pattern=r"^sec-\d{4,}$")]
    title: str
    level: Annotated[int, Field(ge=1)]
    number: str | None = None
    path: list[str] = Field(description="Titles from the top-level section down to this one.")
    parent_id: str | None = None
    page_start: PageNumber
    page_end: PageNumber
    token_count: Count
    summary: str = Field(default="", description="Key sentences copied from the section.")
    interpretation: str | None = Field(default=None, description="LLM-written summary, if one was requested.")
    file: str
    chunk_ids: list[str] = Field(default_factory=list)
    table_ids: list[str] = Field(default_factory=list)


class TableRecord(DataModel):
    id: Annotated[str, Field(pattern=r"^tbl-\d{4,}$")]
    caption: str | None = None
    section_id: str
    page: PageNumber
    rows: Count
    columns: Count
    file: str
    data_file: str
    empty_cell_ratio: Confidence


class ConceptRecord(DataModel):
    file: str
    type: str
    title: str
    description: str


class RemovedLine(DataModel):
    text: str
    pages: list[int]
    position: Literal["header", "footer"]


class IndexFile(DataModel):
    document_id: str
    pages: list[PageRecord]
    sections: list[SectionRecord]
    tables: list[TableRecord]
    concepts: list[ConceptRecord] = Field(default_factory=list, description="Every concept in the bundle.")
    running_lines: list[RemovedLine] = Field(
        default_factory=list, description="Repeated page headers and footers left out of the content."
    )


class TableFile(DataModel):
    id: str
    document_id: str
    caption: str | None = None
    section_id: str
    page: PageNumber
    header: list[str]
    rows: list[list[str]]

    @model_validator(mode="after")
    def _rectangular(self) -> TableFile:
        if any(len(row) != len(self.header) for row in self.rows):
            raise ValueError("every row must have as many cells as the header")
        return self


# --- chunks/chunks.jsonl -----------------------------------------------------------------------


class Chunk(DataModel):
    id: Annotated[str, Field(pattern=r"^chk-\d{5,}$")]
    document_id: str
    source_document: str
    section_id: str
    section_title: str
    section_path: list[str]
    page_start: PageNumber
    page_end: PageNumber
    kind: Literal["text", "list", "table", "mixed"]
    text: Annotated[str, Field(min_length=1)]
    token_count: Count
    priority: Confidence = 0.5
    content_sha256: str
    duplicate_of: str | None = None

    @model_validator(mode="after")
    def _pages_ordered(self) -> Chunk:
        if self.page_end < self.page_start:
            raise ValueError("page_end must not precede page_start")
        return self


# --- optimization.json -------------------------------------------------------------------------


class DuplicateGroup(DataModel):
    kind: Literal["exact", "near"]
    kept: str
    kept_page: int
    duplicate_pages: list[int]
    removed: bool = Field(description="Near duplicates that differ in numbers or modality are kept.")
    similarity: Confidence
    preview: str


class TokenRow(DataModel):
    name: str
    description: str
    tokens: Count
    change_percent: float = Field(description="Change against the raw text baseline; negative is smaller.")


class ContextFit(DataModel):
    window: int
    full_document_fits: bool
    recommendation: str


class OptimizationReport(DataModel):
    document_id: str
    tokenizer: TokenizerInfo
    baseline: str
    token_budget: int | None = None
    rows: list[TokenRow]
    duplicates: list[DuplicateGroup]
    omitted_chunk_ids: list[str] = Field(description="Chunks left out of compact.md to meet the budget.")
    preservation: dict[str, int] = Field(
        description="Numbers and dates in the source versus those still present in compact.md."
    )
    missing_values: list[str] = Field(default_factory=list)
    context_recommendations: list[ContextFit]


PACKAGE_JSON_MODELS: dict[str, type[DataModel]] = {
    ".pdf2okf/manifest.json": Manifest,
    ".pdf2okf/knowledge.json": KnowledgeFile,
    ".pdf2okf/entities.json": EntitiesFile,
    ".pdf2okf/relationships.json": RelationshipsFile,
    ".pdf2okf/index.json": IndexFile,
    ".pdf2okf/optimization.json": OptimizationReport,
}

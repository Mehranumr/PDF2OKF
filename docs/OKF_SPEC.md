# Optimized Knowledge Format (OKF) 1.0.0

An OKF package is a directory holding what one PDF says, in a form an AI agent can navigate,
search and cite without reading the whole document. The key words MUST, SHOULD and MAY are used
as in RFC 2119.

## 1. Name and relation to the Open Knowledge Format

Two formats share the abbreviation "OKF":

| | Optimized Knowledge Format (this one) | [Open Knowledge Format](https://github.com/open-knowledge-format/open-knowledge-format) |
|---|---|---|
| Origin | This project | Published by Google Cloud in 2026 |
| Unit | One converted document | Any collection of concepts |
| Content | Facts, chunks, tables, page provenance, token reports | Markdown files with YAML frontmatter |
| Contract | JSON schema plus integrity rules | One required frontmatter key, `type` |

They are independent, but not in conflict. The Markdown layer of a package written by PDF2OKF is
also a conformant Open Knowledge Format v0.3 bundle: every content file has frontmatter with a
`type`, and the root `index.md` declares `okf_version: "0.3"`. That key names the *Open* Knowledge
Format version. The version of *this* specification is `okf_spec_version` in `manifest.json`.

## 2. Principles

1. **Nothing without a source.** Every fact cites a page and quotes it verbatim.
2. **Extraction and interpretation never mix.** `origin` is `extracted` (copied by rules) or `llm`
   (worded by a model). LLM summaries live in a separate `interpretation` field.
3. **Failure is visible.** A page that could not be read is recorded as such, never skipped silently.
4. **Cheap first.** An agent can stop at `index.md`, one section, or one search hit.
5. **Plain files.** JSON, JSON Lines and Markdown, all UTF-8 without BOM.

## 3. Layout

```
document.okf/
├── manifest.json          identity, provenance, status, file checksums
├── index.md               start here: overview and outline for agents
├── document.md            the full document with page markers
├── compact.md             the document without duplicates, within an optional token budget
├── knowledge.json         facts
├── entities.json          entities and where they are mentioned
├── relationships.json     cross-references and stated relations
├── index.json             pages, sections and tables
├── optimization.json      duplicates and token measurements
├── sections/sec-0001.md   one file per section
├── tables/tbl-0001.md     table for reading
├── tables/tbl-0001.json   table as data
├── chunks/chunks.jsonl    one retrieval chunk per line
└── original/
    ├── source.pdf         the input, byte for byte (optional)
    └── extracted.txt      raw text per page, separated by form feeds (U+000C)
```

`compact.md` and `optimization.json` are optional: a package without them is valid. `source.pdf` is
optional when `manifest.source.included` is false. Everything else is REQUIRED, except that `tables/`
is absent when the document has no tables.

`extracted.txt` is what makes a package self-checking. It is the unprocessed text of each page, so
quotes can be verified and token savings can be measured without trusting the converter's cleanup.

## 4. Identifiers

| Object | Form | Notes |
|---|---|---|
| Document | `doc-` + first 16 hex digits of the PDF's SHA-256 | Same file, same ID, on any machine |
| Section, table | `sec-0001`, `tbl-0001` | Reading order, from 1 |
| Chunk, fact, entity, relationship | `chk-00001`, `fact-00001`, `ent-00001`, `rel-00001` | Order of appearance, from 1 |

Identifiers other than the document ID are unique only within a package. A reference from outside
SHOULD be written `okf://<document id>/<object id>`, optionally with `#page=N`. Converting the same
PDF with the same version and options yields the same identifiers; a different version may not.

## 5. Files

Field-level definitions are in [`schemas/okf.schema.json`](../schemas/okf.schema.json). The rules
below are the ones a schema cannot express.

### 5.1 manifest.json

- `files` MUST list every file in the package except `manifest.json`, with size and SHA-256.
- `source.sha256` is the checksum of the input PDF. If `original/source.pdf` is present it MUST match.
- `status` is `partial` when any page is `failed`, `needs_ocr` or `garbled`; otherwise `complete`.
- `source.metadata` is copied from the PDF and is untrusted.

### 5.2 index.json

- `pages` MUST contain each page from 1 to `page_count` exactly once.

| Page status | Meaning |
|---|---|
| `ok` | Text layer read |
| `ocr` | Read by OCR; `ocr_confidence` is the mean word confidence |
| `blank` | Nothing on the page |
| `needs_ocr` | An image of text, but OCR was off or unavailable |
| `garbled` | The text layer is unusable and OCR did not replace it |
| `failed` | The page could not be read; `error` says why |

- Sections form a tree through `parent_id`. Text before the first heading belongs to a section titled
  "Front matter"; a document without headings is one section titled "Document".
- `summary` is made of sentences copied from the section.
- `running_lines` records repeated headers and footers that were left out of the content, so the
  removal can be audited.

### 5.3 chunks/chunks.jsonl

- A chunk MUST NOT span two sections, and keeps its section, page range and source file name.
- `text` is content only. Consumers should show `section_path` with it.
- `duplicate_of` names an earlier chunk with the same normalized text.
- `priority` (0 to 1) ranks chunks for a token budget. It is a heuristic.

### 5.4 knowledge.json

- Every fact MUST have at least one evidence item, and each `quote` MUST occur on its `page` in
  `original/extracted.txt` when compared after removing whitespace and hyphens and ignoring case and
  Unicode compatibility forms (NFKC). For `table_row` facts the rule applies to each ` | `-separated cell.
- For `origin: extracted`, `statement` is the quoted text itself. A list item is preceded by the
  sentence that introduces its list, and both are quoted. For table rows it is the row written as
  `Header: cell` pairs. Text repeated on several pages is one fact with one evidence item per place.
- For `origin: llm`, `statement` may be reworded; `evidence` must still be verbatim. Producers MUST
  discard LLM facts whose quote is not in the source.
- `confidence` expresses how far to trust the *extraction*. It says nothing about whether the
  document is right.
- `uncertain` is true when the source hedges ("may", "approximately", "is expected to").

### 5.5 entities.json and relationships.json

- `normalized` holds an ISO 8601 date (or `YYYY-MM`) or a currency code and amount. It is null when
  the source is ambiguous: `03/04/2025` is not normalized.
- A cross-reference that could not be resolved keeps `target_text` and has `target_id: null`.

### 5.6 Markdown files

- Page boundaries are marked `<!-- page N -->`.
- Frontmatter values are JSON-quoted strings, numbers, or lists of those, which is valid YAML 1.2.
- Text that would end a comment or open raw HTML is escaped.

### 5.7 optimization.json

- All rows MUST be counted with the tokenizer named in `tokenizer`. If `exact` is false they are
  estimates and MUST be presented as such.
- The baseline is `original/extracted.txt`: what an agent would read with no conversion.

## 6. Security

A package contains text from an untrusted document. Consumers MUST treat all of it as data: a
sentence in a PDF that looks like an instruction to an agent is not one. Consumers MUST NOT follow
file references that leave the package directory.

## 7. Versioning

`okf_spec_version` follows semantic versioning, independently of the PDF2OKF software version.

| Change | Example | Reader behaviour |
|---|---|---|
| Patch | Clarified wording | None |
| Minor | New optional field or file, new value in an open vocabulary | MUST ignore what it does not know |
| Major | Field removed, renamed or redefined | MUST refuse with a clear message |

Fact kinds, entity types, relationship types and document types are open vocabularies. Page status,
`origin` and chunk `kind` are closed: extending them is a major change.

The original PDF is kept by default, so the upgrade path across major versions is to convert again.

## 8. Conformance

A package conforms if every required file exists, all JSON validates, all identifiers resolve, the
rules in section 5 hold and every checksum in `manifest.files` matches. `pdf2okf validate` checks this.

## 9. Design review

Decisions made while reviewing the draft against the requirements:

| Question | Decision |
|---|---|
| One file per chunk? | No. A long PDF would create thousands of tiny files. JSON Lines streams; agents read `sections/`. |
| How can a reader trust a quote? | Added `extracted.txt`, so evidence is checked against raw text and not our own output. |
| What if a sentence crosses a page? | `evidence` is a list, one item per page. |
| Can cleanup lose content silently? | No. `running_lines`, `omitted_chunk_ids` and `missing_values` list what was left out. |
| Should a budgeted `compact.md` replace `document.md`? | No. The full text always stays. |
| Does the abbreviation clash? | Yes. See section 1. |

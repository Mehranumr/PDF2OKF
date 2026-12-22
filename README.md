# PDF2OKF

PDF2OKF turns PDFs into **OKF packages**: folders of structured, searchable knowledge in which every fact quotes the page it came from. AI agents such as Claude Code can then find the right passage and cite it, without reading the whole document again for every question. It is a Claude Code plugin, a standalone command-line tool and an MCP server. It runs on your computer and needs no API key.

**Status:** 0.1.0, beta. [DEVELOPMENT.md](DEVELOPMENT.md) lists what has and has not been tested.

> **Licence note.** This project is MIT, but its PDF library, [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright), is licensed under the **GNU AGPL 3.0 or a commercial licence** from Artifex. This matters if you distribute a product, or offer a network service, that includes PDF2OKF.

## What problem it solves

An agent that answers from a PDF usually loads all of it, every time, and often cannot say where an answer came from. PDF2OKF does the reading once and stores the result, so that the agent can:

- read an overview, then only the section it needs;
- search all converted documents and get passages with document, page and section;
- check any extracted fact against a verbatim quote from the source page.

### Measured token use

Counted with `tiktoken:o200k_base`, against the raw text of the same PDF:

| Document | Pages | Raw text | `document.md` | `compact.md` | `index.md` | One search (5 chunks) |
|---|--:|--:|--:|--:|--:|--:|
| [NIST CSF 2.0](https://nvlpubs.nist.gov/nistpubs/CSWP/NIST.CSWP.29.pdf) | 32 | 14,039 | -12% | -12% | -91% | -89% |
| [BERT paper](https://arxiv.org/abs/1810.04805) | 16 | 17,326 | -8% | -7% | -88% | -92% |
| [Attention Is All You Need](https://arxiv.org/abs/1706.03762) | 15 | 10,135 | -3% | -2% | -81% | -89% |
| Included sample | 2 | 563 | +19% | +15% | +15% | -51% |

**The saving comes from reading less, not from compression.** The full text stays about the same size, and very short PDFs get bigger. Every conversion prints this table for your document. Counts are offline estimates, marked `ESTIMATED`, unless you choose a real tokenizer.

## Why not just Markdown?

| | PDF to Markdown | OKF package |
|---|---|---|
| Text, headings, tables | Yes | Yes, as Markdown and as data |
| Facts with kind, page, quote and confidence | No | Yes |
| Page and section for every passage | Rarely | Always |
| Unreadable pages | Often silently missing | Recorded; the package is marked `partial` |
| Machine text kept apart from interpretation | No | `origin` is `extracted` or `llm` |
| Can be validated | No | JSON Schema, checksums and reference checks |

OKF here means **Optimized Knowledge Format**. It is separate from the *Open* Knowledge Format published by Google Cloud, but the Markdown files in each package follow the conventions of Open Knowledge Format 0.3 as well. See the [specification](docs/OKF_SPEC.md#1-name-and-relation-to-the-open-knowledge-format).

## Installation

You need Python 3.11 or newer. [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html) is needed only for scanned PDFs.

### Claude Code plugin

```
/plugin marketplace add Mehranumr/PDF2OKF
/plugin install pdf2okf@pdf2okf
```

The first command you run creates a private Python environment in the plugin's data folder, which downloads up to 100 MB. Your own Python packages are not changed.

### Command line

```bash
git clone https://github.com/Mehranumr/PDF2OKF && cd PDF2OKF
pip install .                 # or: pip install ".[tiktoken,mcp]"
pdf2okf doctor                # shows what is installed and working
```

| Extra | Adds |
|---|---|
| `docling` | Layout-model extraction, for borderless tables and complex pages (large download) |
| `tiktoken` | Exact token counts for OpenAI vocabularies |
| `mcp` | MCP server |
| `qdrant` | Semantic search |
| `anthropic`, `openai` | Optional LLM extraction |

## Use in Claude Code

| Command | Does |
|---|---|
| `/pdf2okf:convert report.pdf` | Converts, validates and indexes a PDF |
| `/pdf2okf:search notice period for termination` | Answers from converted documents, with page references |
| `/pdf2okf:inspect report.okf` | Shows outline, facts and extraction problems |
| `/pdf2okf:validate report.okf` | Checks a package |
| `/pdf2okf:optimize report.okf --token-budget 4000` | Rebuilds the compact version and measures tokens |
| `/pdf2okf:stats` | Lists documents, history and token totals |

The plugin also adds four skills, a `document-analyst` agent, an MCP server, and a hook that mentions the package when Claude is about to read a PDF that was already converted.

- **Windows:** in sessions that use PowerShell instead of Bash, Claude Code asks for approval before each PDF2OKF command.
- **MCP server:** it starts once the environment exists, so run `/pdf2okf:stats` first, then `/mcp` to reconnect. It is started with `python3`; on Windows set the plugin's *Python command* to `python` with `/plugin configure pdf2okf@pdf2okf`. The slash commands work without it.
- **Extras in the plugin:** run `scripts/pdf2okf.sh --data <plugin data folder> setup docling`, or ask Claude to do it.

## Command line

```bash
pdf2okf convert contract.pdf                         # writes contract.okf next to the PDF
pdf2okf convert *.pdf -o knowledge/                  # several files
pdf2okf convert scan.pdf --ocr-lang eng+urd          # scanned, two languages
pdf2okf search "termination notice" --page 5-20      # search the library
pdf2okf search "notice" --package contract.okf       # search one package, without the library
pdf2okf read contract.okf --section 4.2              # one section
pdf2okf validate contract.okf --strict               # warnings count as failures
pdf2okf optimize contract.okf --token-budget 4000 --tokenizer tiktoken:o200k_base
pdf2okf dashboard                                    # local web view
```

`convert`, `inspect`, `search`, `validate`, `optimize`, `stats` and `doctor` accept `--json`. Exit codes: 0 success, 1 invalid package or a failed file in a batch, 2 wrong input, 3 other failure.

### MCP server for other clients

```json
{ "mcpServers": { "pdf2okf": { "command": "pdf2okf", "args": ["mcp"] } } }
```

Tools: `search_documents`, `list_documents`, `read_document`, `convert_pdf`.

## The OKF package

```
contract.okf/
  manifest.json        identity, source hash, extraction details, warnings, checksums
  index.md             overview and outline: start here
  document.md          full text with headings, tables and page markers
  compact.md           full text without duplicates, optionally within a token budget
  knowledge.json       facts
  entities.json        organizations, laws, dates, amounts, ...
  relationships.json   cross-references and definitions
  index.json           pages, sections and tables
  optimization.json    token report and what was removed
  chunks/chunks.jsonl  passages for retrieval
  sections/, tables/   one file each
  original/            the PDF and the raw text of each page
```

A fact:

```json
{
  "id": "fact-00007",
  "kind": "requirement",
  "statement": "An applicant must submit the following documents: b) the memorandum and articles of association;",
  "origin": "extracted",
  "source_page": 1,
  "section": "2. Registration Requirements",
  "confidence": 0.9,
  "uncertain": false,
  "evidence": [
    { "page": 1, "quote": "An applicant must submit the following documents:" },
    { "page": 1, "quote": "b) the memorandum and articles of association;" }
  ]
}
```

The validator looks up each quote in the raw text of the page it names. Read the [specification](docs/OKF_SPEC.md), the [JSON Schema](schemas/okf.schema.json) or a complete [example package](examples/company-registration.okf/index.md).

## Architecture

```mermaid
flowchart LR
  PDF[PDF] --> E{Engine}
  E -->|default| M[PyMuPDF]
  E -->|optional| D[Docling]
  M -. scanned pages .-> T[Tesseract OCR]
  M --> L[Layout: headings, tables, reading order]
  T --> L
  D --> S
  L --> S[Sections]
  S --> C[Semantic chunks]
  C --> F[Facts, entities, references]
  F -. only with --llm .-> LLM[LLM provider]
  LLM -. quotes are checked .-> F
  F --> P[(OKF package)]
  P --> V[Validator]
  P --> O[Token report]
  P --> X[(Search library: SQLite FTS5)]
  X --> CLI & MCP[MCP server] & UI[Dashboard]
  CLI --> CC[Claude Code plugin]
  MCP --> CC
```

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

### Extraction methods

| Method | Used for | Notes |
|---|---|---|
| PyMuPDF (default) | PDFs with text | Fast. Finds tables that have ruled lines |
| Tesseract | Pages that are scanned or have broken text | Automatic when installed. Facts from OCR get a lower confidence |
| Docling (`--engine docling`) | Borderless tables, complex layouts | Slower. Downloads models on first use |
| LLM (`--llm`) | Extra facts and section summaries | Off by default. Facts are kept only if their quote is in the source text; summaries are stored as interpretation |

Facts are found by rules (words such as *must*, *shall not*, *means*, amounts, dates), not by a model, so results are repeatable.

## Configuration

Options on the command line win over the environment.

| Variable | Meaning |
|---|---|
| `PDF2OKF_HOME` | Library folder (default `~/.pdf2okf`) |
| `PDF2OKF_ENGINE` | `pymupdf` or `docling` |
| `PDF2OKF_OCR_LANG` | Tesseract languages, e.g. `eng+fra` |
| `PDF2OKF_TESSERACT` | Path of the Tesseract program |
| `PDF2OKF_PASSWORD` | Password for encrypted PDFs |
| `PDF2OKF_TOKENIZER` | `heuristic` or `tiktoken:<encoding>` |
| `PDF2OKF_MAX_FILE_MB`, `PDF2OKF_MAX_PAGES` | Input limits |
| `PDF2OKF_LLM_MODEL` | Model for `--llm` |
| `PDF2OKF_EMBEDDER` | Embedding model for semantic search: `ollama:<model>` (local) or `openai:<model>` |
| `PDF2OKF_QDRANT_URL`, `PDF2OKF_QDRANT_API_KEY` | Qdrant server; without it Qdrant runs embedded |
| `PDF2OKF_PYTHON` | Python for the plugin's shell scripts |
| `PDF2OKF_LOG_JSON` | Log as JSON lines |

### Optional LLM

A provider is used only when you pass `--llm`; a key in the environment is never enough. `anthropic` and `openai` receive the document's text. `ollama` sends it only to your own Ollama server.

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
pdf2okf convert policy.pdf --llm anthropic --llm-max-chunks 50
pdf2okf convert policy.pdf --llm ollama --llm-model <model>
```

The default Anthropic model is `claude-opus-5-6`, which requires 30-day data retention. If a provider fails, the conversion finishes with the rule-based result and a warning.

## Limitations

- **Fact finding is English only.** Other languages get text, sections, chunks and search, but few or no facts.
- Facts are sentences selected by rules. Some will be trivial and some important ones will be missed. Confidence is a rule-based score, not a probability.
- Borderless tables are read as text unless you use Docling. Tables that continue on the next page are stored as two tables.
- Labels inside figures appear as stray text. Images, charts and formulas are not interpreted.
- Two-column pages are supported; more complex layouts may be read in the wrong order.
- OCR makes mistakes, and on multi-column scans they are more likely. Check important values against the PDF.
- Keyword search does not know synonyms. Semantic search needs the `qdrant` extra and an embedding model.
- A 992-page PDF took about 3 minutes on the development computer.

## Roadmap

1. Fact rules for more languages
2. Merging tables across pages
3. Figure and caption extraction
4. Incremental updates when a PDF changes
5. Publication on PyPI

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Report security problems as described in [SECURITY.md](SECURITY.md).

## Licence

[MIT](LICENSE) for this project's code. PyMuPDF is AGPL 3.0 or commercial; see the note at the top.

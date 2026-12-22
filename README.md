# PDF2OKF

PDF2OKF converts PDFs to the [**Open Knowledge Format (OKF)**](https://github.com/open-knowledge-format/open-knowledge-format), Google Cloud's open format for knowledge that people and AI agents share. The result is a folder of linked Markdown files with YAML metadata, in which every extracted claim cites its PDF page. It is a Claude Code plugin, a standalone command-line tool and an MCP server. It runs on your computer and needs no API key.

PDF2OKF is an independent project, not made or endorsed by Google.

**Status:** 0.1.0, beta. [DEVELOPMENT.md](DEVELOPMENT.md) lists what has and has not been tested.

> **Licence note.** This project is MIT, but its PDF library, [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright), is licensed under the **GNU AGPL 3.0 or a commercial licence** from Artifex. This matters if you distribute a product, or offer a network service, that includes PDF2OKF.

## What problem it solves

An agent that answers from a PDF usually loads all of it, every time, and often cannot say where an answer came from. PDF2OKF does the reading once and stores the result, so that the agent can:

- read an overview, then only the section it needs;
- search all converted documents and get passages with document, page and section;
- follow links between terms, rules and the sections they come from;
- check any extracted claim against the page it cites.

### Measured token use

Counted with `tiktoken:o200k_base`, against the raw text of the same PDF:

| Document | Pages | Raw text | Full text | `document.md` (outline) | One search (5 passages) |
|---|--:|--:|--:|--:|--:|
| [NIST CSF 2.0](https://nvlpubs.nist.gov/nistpubs/CSWP/NIST.CSWP.29.pdf) | 32 | 14,039 | -12% | -94% | -89% |
| [BERT paper](https://arxiv.org/abs/1810.04805) | 16 | 17,326 | -8% | -92% | -92% |
| [Attention Is All You Need](https://arxiv.org/abs/1706.03762) | 15 | 10,135 | -4% | -90% | -89% |

Every conversion prints such a report for your document. **The saving comes from reading less, not from compression**: the full text stays about the same size, and very short PDFs get bigger. Counts are offline estimates, marked `ESTIMATED`, unless you choose a real tokenizer.

## Why not just Markdown?

| | PDF to Markdown | OKF bundle from PDF2OKF |
|---|---|---|
| Structure | One long file | Linked concepts: sections, tables, definitions, requirements, organizations, laws |
| Source of a claim | Rarely given | Footnote to the PDF page |
| Unreadable pages | Often silently missing | Listed as warnings; affected concepts are marked `draft` |
| Text worded by a model | Not marked | Under a heading that names the model |
| Standard format for other OKF tools | No | Written to OKF 0.3 |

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
| `/pdf2okf:validate report.okf` | Checks a bundle |
| `/pdf2okf:optimize report.okf --token-budget 4000` | Rebuilds the compact version and measures tokens |
| `/pdf2okf:stats` | Lists documents, history and token totals |

The plugin also adds four skills, a `document-analyst` agent, an MCP server, and a hook that mentions the bundle when Claude is about to read a PDF that was already converted.

- **Windows:** in sessions that use PowerShell instead of Bash, Claude Code asks for approval before each PDF2OKF command.
- **MCP server:** it starts once the environment exists, so run `/pdf2okf:stats` first, then `/mcp` to reconnect. It is started with `python3`; on Windows set the plugin's *Python command* to `python` with `/plugin configure pdf2okf@pdf2okf`. The slash commands work without it.
- **Extras in the plugin:** run `scripts/pdf2okf.sh --data <plugin data folder> setup docling`, or ask Claude to do it.

## Command line

```bash
pdf2okf convert contract.pdf                         # writes contract.okf next to the PDF
pdf2okf convert *.pdf -o knowledge/                  # several files
pdf2okf convert scan.pdf --ocr-lang eng+urd          # scanned, two languages
pdf2okf search "termination notice" --page 5-20      # search the library
pdf2okf search "notice" --bundle contract.okf       # search one bundle, without the library
pdf2okf read contract.okf --section 4.2              # one section
pdf2okf validate contract.okf --strict               # warnings count as failures
pdf2okf optimize contract.okf --token-budget 4000 --tokenizer tiktoken:o200k_base
pdf2okf dashboard                                    # local web view
```

`convert`, `inspect`, `search`, `validate`, `optimize`, `stats` and `doctor` accept `--json`. Exit codes: 0 success, 1 invalid bundle or a failed file in a batch, 2 wrong input, 3 other failure.

### MCP server for other clients

```json
{ "mcpServers": { "pdf2okf": { "command": "pdf2okf", "args": ["mcp"] } } }
```

Tools: `search_documents`, `list_documents`, `read_document`, `convert_pdf`.

## The OKF bundle

```
contract.okf/
  index.md, log.md       bundle metadata and history
  document.md            overview and outline: start here
  sections/, tables/     the text, copied
  definitions/, requirements/, organizations/, laws/, standards/
  references/source.pdf  the original
  .pdf2okf/              search and verification data, not part of the bundle
```

[docs/BUNDLE_LAYOUT.md](docs/BUNDLE_LAYOUT.md) explains how a PDF is mapped to OKF. There is a complete [example bundle](examples/company-registration.okf/index.md).

`pdf2okf validate` checks any bundle against the OKF 0.3 rules. For its own bundles it also looks up each extracted quote in the raw text of the page it names.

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
  F --> P[(OKF bundle)]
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

- **Definitions and requirements work best in rule-like documents** such as laws, policies and contracts. Research papers give few useful ones.
- **They are found in English only.** Other languages get sections, tables and search.
- Search uses the text as converted. Edits you make to concept files are not searched.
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

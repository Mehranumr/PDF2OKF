# Architecture

## Modules

| Bundle | Responsibility |
|---|---|
| `extraction` | PDF to pages of typed blocks (`ir.py`). `pymupdf_engine`, `docling_engine`; `reader` reads pages, `layout` finds headings, order and running lines |
| `ocr` | Tesseract as a separate process |
| `intelligence` | Language, document type, sections, facts, entities, references, optional LLM pass |
| `chunking` | Splits sections where the vocabulary changes |
| `compiler` | Writes and reads bundles |
| `optimization` | Duplicates, token budget, token report |
| `validation` | JSON Schema and integrity checks |
| `retrieval` | SQLite FTS5 library, optional Qdrant index |
| `providers` | LLM adapters |
| `cli`, `mcp_server.py`, `dashboard` | Interfaces; all use `service.py` |

The output format is Open Knowledge Format 0.3; `compiler/concepts.py` writes it and `validation/okf.py` checks it. `models.py` defines the data files in `.pdf2okf`, and their JSON Schema is generated from it.

## Conversion

```mermaid
sequenceDiagram
  participant U as CLI or MCP
  participant P as pipeline
  participant E as engine
  participant L as LLM (optional)
  participant V as validator
  U->>P: convert(pdf, options)
  P->>E: extract, page by page
  E-->>P: blocks, page status, warnings
  P->>P: sections, chunks, facts, entities
  opt --llm was given
    P->>L: one chunk at a time, as untrusted text
    L-->>P: facts with quotes
    P->>P: drop facts whose quote is not in the chunk
  end
  P->>P: write to a temporary folder
  P->>V: validate
  P->>P: move into place, all at once
  P-->>U: bundle, report, warnings
```

A failed conversion leaves no partial bundle. `--force` replaces only folders that PDF2OKF wrote and that hold no other files.

## Decisions

- **Chunks are cut at topic changes.** Neighbouring paragraphs are compared by vocabulary; size limits only decide when a cut is needed. Tables and lists keep their introduction.
- **Duplicates.** Exact repeats are removed from `compact.md` with a pointer to the first one. Near repeats are removed only if they differ in articles and similar words, so a changed amount, date or name always survives. Other files keep everything.
- **Search** uses BM25 with stemming, falls back from all words to any word and says so. Query text is always treated as words, never as query syntax.
- **LLM output is not trusted.** A fact needs a verbatim quote; everything else is stored as interpretation.

## Plugin

`scripts/pdf2okf.sh` and `pdf2okf.ps1` find Python and start `launcher.py`, which keeps a virtual environment in the plugin's data folder and rebuilds it when dependencies change. The code always runs from the installed plugin version. Python runs with `-P`, so files in the user's project cannot replace modules. The MCP server never installs anything at start-up, because that would exceed the client's time limit.

## Extending

- **Engine:** implement `extract(path, options) -> ExtractedDocument` and register it in `extraction/base.py`.
- **LLM provider:** implement `complete_json(system, prompt, schema)` and register it in `providers/base.py`. Raise `ProviderError`, with `retryable` set correctly.

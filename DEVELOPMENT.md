# Development status

Last updated: 2026-12-22, version 0.1.0.

## Completed

All ten phases of the original plan have working code: research, output in Google Cloud's Open Knowledge Format 0.3, extraction, chunking and compilation, optimization and retrieval, command line, plugin, MCP server, dashboard, and tests with documentation.

## How it was checked

Everything ran on one Windows 11 computer with Python 3.12, PyMuPDF 2.3 and Tesseract 5.5.6.

| Check | How |
|---|---|
| Automated tests | Text, scanned, table, large, multi-language, image, damaged, encrypted and duplicate-content PDFs; invalid packages; search; token counts; provider failures; command line, dashboard, MCP and hook |
| Bundle format | The project's own checker (`validation/okf.py`), written from the OKF 0.3 specification |
| Real PDFs | NIST CSF 2.0 and two arXiv papers: converted and valid |
| Large PDF | 992 pages (NIST CSF 2.0 repeated 31 times): 132 s with three other conversions running |
| Docling | Sample PDF: headings and table correct |
| Clean install | Wheel installed in a new environment; validate and search work |
| Plugin installation | Installed from GitHub, before the change to Open Knowledge Format output |
| Plugin in Claude Code | All six commands and the Read hook ran in non-interactive sessions with Git Bash, before the same change |
| MCP server | A client called it through the plugin's launcher |
| Token estimate | Between 0.84 and 1.11 times `o200k_base` on 11 samples (English, German, Russian, Arabic, Urdu, Chinese, JSON, Markdown, code) |

## Not checked

- Linux and macOS. The CI workflow covers them but has never run.
- **Google's own OKF validator and viewer have not been run on the output.**
- Real LLM services. The adapters were tested with fakes against the real SDK packages, and Ollama against a local stand-in server.
- Semantic search with a real embedding model or a Qdrant server; tests use embedded Qdrant with a fake model.
- The MCP server started by Claude Code itself. On the test computer `python3` is a Microsoft Store placeholder, so it did not start with the default setting.
- Accuracy of extracted facts. There is no labelled data set, so no precision or recall figure exists.

## Design decisions

- **Output is the Open Knowledge Format.** An earlier draft used its own format. Search and verification data now sit in `.pdf2okf`, which OKF excludes from the bundle. See `docs/BUNDLE_LAYOUT.md`.
- **Edited bundles fail validation.** Any change after conversion is a checksum error, also a legitimate one such as adding a `verified` entry.
- **PyMuPDF** was chosen for speed and accuracy despite its AGPL licence. Replacing it means writing another engine; nothing else depends on it.
- **Three required dependencies.** The rest are extras.
- **Rules before models.** Results are repeatable and need no key.
- **Raw page text is stored**, so that quotes can be verified and token savings have an honest baseline.
- **PyMuPDF's neural table detector is off.** It takes seconds to load; ruled tables do not need it.
- **PowerShell starter.** Windows sessions may have no Bash tool. No permission rule was found that matches a script started with `&`, so those sessions ask for approval.

More in `docs/ARCHITECTURE.md`.

## Pending

- Items in the README roadmap
- An icon for the plugin
- A labelled set of PDFs to measure fact quality

## Known limitations

See the README. Also for developers:

- The text of a whole document is held in memory during conversion; page objects and images are not.
- Hyphens at line ends are removed, which joins some real compounds ("task-specific" becomes "taskspecific").
- A footnote number can end up at the start of a sentence.

# Security

## Reporting

Use **Security > Report a vulnerability** on the [GitHub repository](https://github.com/Mehranumr/PDF2OKF/security). Please do not open a public issue. Only the latest version receives fixes.

## What PDF2OKF protects against

PDFs and packages are treated as untrusted.

| Risk | Measure |
|---|---|
| Active content in PDFs | JavaScript, launch actions and embedded files are never run or extracted; a warning says they exist |
| Oversized input | Limits on file size, page count, rendered pixels and OCR time |
| Path traversal in packages | Every path is resolved and must stay inside the package |
| Overwriting files | Nothing is replaced without `--force`, and only folders PDF2OKF wrote |
| Command injection | Programs are started with argument lists, never through a shell |
| Search syntax and SQL injection | Queries are quoted and bound as parameters |
| Markup in document text | HTML is escaped in Markdown files; the dashboard inserts text only, under a strict content policy |
| Access to the dashboard | Listens on 127.0.0.1, is read-only and rejects other host names |

## Data and network

Nothing leaves your computer by default. Exceptions, all optional:

- `--llm anthropic` and `--llm openai` send document text to that service.
- `PDF2OKF_EMBEDDER` and `PDF2OKF_QDRANT_URL` send text or vectors to the services you configure.
- `docling` and `tiktoken` download models or vocabularies on first use. The plugin installs Python packages from PyPI.

Keys are read from the environment and never written to packages or logs. Packages contain the document's text and, unless you use `--no-original`, the PDF itself: protect them like the original. The library in `~/.pdf2okf` also contains the text.

## What it cannot prevent

- **Prompt injection.** A PDF can contain text addressed to an AI. The plugin tells Claude to treat passages as data, which reduces the risk but does not remove it.
- **Bugs in parsers.** PyMuPDF and Tesseract are native code. Keep them updated, and use a container or virtual machine for hostile files.

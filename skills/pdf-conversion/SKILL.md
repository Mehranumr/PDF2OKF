---
name: pdf-conversion
description: Converts PDFs into OKF bundles that can be searched and cited. Use when the user wants to work with a long PDF, ask several questions about one, extract its text or tables, read a scanned PDF, or build a searchable set of documents. Not for editing, merging or filling PDFs, or for a quick look at a page or two.
---

# Converting PDFs

With Bash, or with PowerShell if there is no Bash tool (second line):

```
"${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.sh" --data "${CLAUDE_PLUGIN_DATA}" convert '<file.pdf>'
& "${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.ps1" --data "${CLAUDE_PLUGIN_DATA}" convert '<file.pdf>'
```

The bundle `<file>.okf` appears next to the PDF. It follows Google Cloud's Open Knowledge Format 0.3. Start with its `document.md`, then open single concepts from `sections/`, `definitions/`, `requirements/` and the other folders, or search. The `.pdf2okf` folder is internal data; do not read it whole.

| Situation | Option |
|---|---|
| Scanned pages | Read automatically if Tesseract is installed; check with `doctor` |
| Text in another language | `--ocr-lang urd+eng` (only matters for OCR) |
| Text layer is wrong | `--ocr force` |
| Tables without lines, complex layout | `--engine docling`, after `setup docling` (large download; ask first) |
| Password | The user sets `PDF2OKF_PASSWORD`; do not put passwords in commands |
| Bundle exists | `--force` replaces it; ask first |

A `partial` status means some pages are missing. Tell the user which ones before answering from the document.

Conversion is local. `--llm anthropic` and `--llm openai` send the text to that company: use them only when asked.

---
name: document-validation
description: Checks whether a converted PDF is complete and trustworthy. Use when the user doubts a conversion, pages or tables look wrong, or a package will be shared or relied on.
---

# Validating a package

With Bash, or with PowerShell if there is no Bash tool (second line):

```
"${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.sh" --data "${CLAUDE_PLUGIN_DATA}" validate '<package.okf>' --json
& "${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.ps1" --data "${CLAUDE_PLUGIN_DATA}" validate '<package.okf>' --json
```

Exit code 0 is valid, 1 is invalid, 2 or 3 means the check could not run.

| Code | Meaning | Remedy |
|---|---|---|
| `unread-page`, `low-ocr-confidence` | Text is missing or doubtful | Install Tesseract, set `--ocr-lang`, or `--ocr force` |
| `empty-page` | Page read but without content | Compare with the PDF |
| `missing-section` (warning) | Numbering skips a section | A heading was probably missed; look at that page |
| `table-quality` | Mostly empty or unnamed columns | Compare with the PDF; try `--engine docling` |
| `missing-citation` | A quote is not on its page | Do not rely on that fact; convert again |
| `checksum`, `metadata`, `broken-reference`, `schema` | Changed or damaged after conversion | Convert again |

Validation shows that the package is consistent with the text that was read. It cannot show that OCR read the page correctly: for critical figures, check the PDF page itself.

Never edit files in a package to make a check pass.

# Contributing

Bug reports with a small PDF that shows the problem are the most useful contribution. Do not attach confidential documents.

## Set up

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev,mcp,tiktoken,anthropic,openai,qdrant]"
```

Install Tesseract to run the OCR tests; without it they are skipped.

## Before a pull request

```bash
ruff format . && ruff check .
mypy
python scripts/generate_schema.py --check     # run without --check after changing models.py
pytest -n 4
pytest -m docling                             # only with the docling extra; downloads models
claude plugin validate . --strict             # after changing plugin files
```

## Rules

- Tests are deterministic and never call a real LLM service. Test PDFs are generated in code (`scripts/sample_pdfs.py`).
- Never invent content: if something is uncertain, mark it or leave it out.
- Bundles must conform to the Open Knowledge Format. Describe layout changes in `docs/BUNDLE_LAYOUT.md`; raise `DATA_VERSION` when files in `.pdf2okf` change incompatibly.
- State token savings only with the tokenizer used and the baseline.
- New required dependencies need a strong reason; prefer an extra.

To try the plugin from a checkout: `claude --plugin-dir .`

For a release, set the version in `src/pdf2okf/__init__.py` and `.claude-plugin/plugin.json` (a test compares them) and update `CHANGELOG.md`. Users of the plugin get an update only when the version changes.

Contributions are accepted under the MIT licence.

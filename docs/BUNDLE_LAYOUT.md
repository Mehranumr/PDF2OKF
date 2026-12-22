# How PDF2OKF maps a PDF to the Open Knowledge Format

PDF2OKF writes bundles in the [Open Knowledge Format (OKF) 0.3](https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md), published by Google Cloud. That specification defines the format. This page only describes the choices it leaves to the producer.

## Layout

```
contract.okf/
├── index.md             bundle metadata (okf_version) and the list of folders
├── log.md               history of conversions
├── document.md          the document: warnings and outline. Agents start here
├── sections/            the full text, one concept per section
├── tables/              one concept per table
├── definitions/         one concept per defined term
├── requirements/        what a section requires, forbids or permits
├── organizations/       organizations named in the document
├── laws/, standards/    laws and technical standards named in the document
├── references/
│   └── source.pdf       the original PDF, an asset
└── .pdf2okf/            not part of the bundle: data for search and checks
```

Folders without content are left out, and every concept folder has an `index.md`.

## Concepts

| `type` | Made from | `status` |
|---|---|---|
| `Document` | The whole PDF | `draft` if pages could not be read |
| `Document Section` | A heading and its text, copied | `draft` if a page was read badly, or a model wrote a summary |
| `Table` | A table, copied | `draft` if mostly empty |
| `Definition` | Sentences such as "X means ..." | `draft` |
| `Requirements` | Sentences with *must*, *shall not*, *may* and similar | `draft` |
| `Organization`, `Law`, `Standard` | Names found in the text | `draft` |

The last three rows are selected by rules and nobody has reviewed them, which is what `draft` means in OKF. After a review, a person can add a `verified` entry and remove the status. `pdf2okf validate` then reports a checksum error for that file, because it differs from the conversion.

## Provenance

- Each claim ends with a footnote such as `[^p2]`. It matches an entry in `sources` whose `resource` is `/references/source.pdf#page=2`.
- Sections cite the PDF once. Page changes inside the text are marked `<!-- page N -->`.
- With `--no-original` the PDF is not copied. `sources` then describes the file by name and SHA-256.
- `generated.by` is `pdf2okf/<version>`. PDF2OKF never writes `verified`.
- Text worded by a language model (only with `--llm`) stands under a heading that names the model.

Keys that OKF does not define start with `x-pdf2okf-`: `id`, `pages`, `path`, `sha256`, `language`.

## The `.pdf2okf` folder

OKF excludes names that start with a dot, so readers of the bundle ignore this folder. It can be deleted; the bundle stays complete, but `pdf2okf` can then no longer search it or check its quotes.

| File | Holds |
|---|---|
| `manifest.json` | Source hash, extraction details, warnings, file checksums |
| `index.json` | Pages, sections, tables and concepts |
| `knowledge.json`, `entities.json`, `relationships.json` | Facts with page and verbatim quote, names, cross-references |
| `chunks.jsonl`, `tables/*.json` | Search passages, table data |
| `extracted.txt` | Raw text of each page, used to check quotes and as the token baseline |
| `full.md`, `compact.md`, `optimization.json` | Text in one file, the same without duplicates, token report |

Fields are defined in [`schemas/pdf2okf-data.schema.json`](../schemas/pdf2okf-data.schema.json).

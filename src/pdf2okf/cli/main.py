"""Command-line interface. Results go to stdout, messages to stderr.

Exit codes: 0 success, 1 a bundle is invalid, 2 wrong usage or input, 3 any other failure.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections.abc import Callable, Sequence
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from .. import OKF_VERSION, __version__
from ..config import DEFAULT_MAX_FILE_MB, DEFAULT_MAX_PAGES, ConvertOptions, data_home
from ..errors import InputError, Pdf2OkfError
from ..logs import configure, get_logger
from ..models import DOCUMENT_TYPES, OptimizationReport

log = get_logger("cli")


def _emit(args: argparse.Namespace, data: Any, text: Callable[[], str]) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else text())


def _token_lines(report: OptimizationReport) -> list[str]:
    kind = "counted" if report.tokenizer.exact else "ESTIMATED"
    lines = [f"Tokens ({kind} with {report.tokenizer.name}):"]
    for row in report.rows:
        change = "baseline" if row.name == "raw_text" else f"{row.change_percent:+.0f}%"
        lines.append(f"  {row.name:<12} {row.tokens:>9,}  {change:>8}  {row.description}")
    return lines


def cmd_convert(args: argparse.Namespace) -> int:
    from ..service import convert_and_index

    options = {k: v for k, v in vars(args).items() if k in ConvertOptions.__dataclass_fields__ and v is not None}
    output = Path(args.output) if args.output else None
    if len(args.input) > 1 and output and output.suffix.lower() == ".okf":
        raise InputError("--output must be a folder when several PDFs are given.")
    results, failed = [], 0
    for name in args.input:
        source = Path(name)

        def progress(done: int, total: int, label: str = source.name) -> None:
            if sys.stderr.isatty() and args.verbose >= 0:
                print(f"\r{label}: page {done}/{total}", end="\n" if done == total else "", file=sys.stderr)

        try:
            package, report, seconds = convert_and_index(
                source, output, ConvertOptions(**options), args.force, not args.no_index, progress
            )
        except Pdf2OkfError as exc:
            if len(args.input) == 1:
                raise
            failed += 1
            _print_error(exc)
            results.append({"source": name, "error": exc.message})
            continue
        manifest = package.manifest
        failed += not report.valid
        results.append(
            {
                "source": name,
                "bundle": str(package.path),
                "document_id": manifest.document_id,
                "title": manifest.title,
                "status": manifest.status,
                "valid": report.valid,
                "counts": manifest.counts.model_dump(),
                "warnings": manifest.warnings,
                "seconds": round(seconds, 2),
                "tokens": [r.model_dump() for r in package.optimization.rows] if package.optimization else [],
                "tokenizer": manifest.tokenizer.model_dump(),
            }
        )
        if not args.json:
            c = manifest.counts
            lines = [
                f"Converted {source.name} -> {package.path}",
                f"  {manifest.title} [{manifest.document_type}, {manifest.language}, {manifest.page_count} page(s)], "
                f"status {manifest.status}, {seconds:.1f} s",
                f"  {c.concepts} concepts (OKF {manifest.okf_version}), "
                f"including {c.sections} sections and {c.tables} tables; {c.facts} facts",
            ]
            lines += [f"  Warning: {w}" for w in manifest.warnings]
            lines.append(
                "  Validation: passed"
                if report.valid
                else f"  Validation: {report.errors} error(s); run pdf2okf validate"
            )
            if package.optimization:
                lines += _token_lines(package.optimization)
            print("\n".join(lines))
    if args.json:
        print(json.dumps(results if len(args.input) > 1 else results[0], ensure_ascii=False, indent=2))
    return 1 if failed else 0


def cmd_inspect(args: argparse.Namespace) -> int:
    from ..service import inspect_package, open_package

    data = inspect_package(open_package(args.package))

    def text() -> str:
        m = data["manifest"]
        lines = [
            f"{m['title']}",
            f"  ID          {m['document_id']}",
            f"  Bundle      {data['package']}",
            f"  Source      {m['source']['filename']} ({m['source']['size_bytes']:,} bytes)",
            f"  Type        {m['document_type']} (confidence {m['document_type_confidence']})",
            f"  Language    {m['language']}",
            f"  Pages       {m['page_count']} {m['extraction']['pages_by_status']}",
            f"  Engine      {m['extraction']['name']} {m['extraction']['version']}"
            + (f", {m['extraction']['ocr_engine']}" if m["extraction"]["ocr_engine"] else ""),
            f"  Processed   {m['processed_at']} by {m['generator']} (OKF {m['okf_version']})",
            f"  Status      {m['status']}",
            f"  Concepts    {data['concepts_by_type']}",
            f"  Facts       {data['facts_by_kind']}",
        ]
        if m.get("llm"):
            lines.append(
                f"  LLM         {m['llm']['provider']} {m['llm']['model']}: "
                f"{m['llm']['facts_accepted']} facts accepted, "
                f"{m['llm']['facts_rejected']} rejected"
            )
        lines += [f"  Warning     {w}" for w in m["warnings"]]
        lines.append("Sections:")
        limit = None if args.all else 60
        for s in data["sections"][:limit]:
            lines.append(
                f"  {s['id']}  {'  ' * (s['level'] - 1)}{s['title']}  (p. {s['pages'][0]}, {s['tokens']} tokens)"
            )
        if limit and len(data["sections"]) > limit:
            lines.append(f"  ... {len(data['sections']) - limit} more (use --all)")
        return "\n".join(lines)

    _emit(args, data, text)
    return 0


def _page_range(value: str) -> tuple[int, int]:
    first, _, last = value.partition("-")
    try:
        start, end = int(first), int(last or first)
    except ValueError:
        start, end = 0, 0
    if not 1 <= start <= end:
        raise argparse.ArgumentTypeError("use a page such as 5 or a range such as 5-8")
    return start, end


def cmd_search(args: argparse.Namespace) -> int:
    from ..compiler.package import OkfPackage
    from ..retrieval.library import Library, SearchFilters

    pages = args.page or (None, None)
    filters = SearchFilters(
        document=args.document,
        section=args.section,
        page=pages[0],
        page_to=pages[1],
        document_type=args.type,
        language=args.language,
        kind=args.kind,
    )
    with Library.memory(OkfPackage(args.package)) if args.package else Library() as library:
        response = library.search(args.query, args.mode, filters, args.limit)

    def text() -> str:
        lines = [f"Note: {n}" for n in response.notes]
        if not response.hits:
            lines.append(f"No matches in {response.documents_searched} document(s).")
        for i, hit in enumerate(response.hits, 1):
            pages_ = f"p. {hit.page_start}" + (f"-{hit.page_end}" if hit.page_end != hit.page_start else "")
            lines += [
                f"[{i}] {hit.document}, {pages_}, {hit.section}  (score {hit.score})",
                hit.content,
                f"    {hit.source}",
                "",
            ]
        return "\n".join(lines).rstrip()

    _emit(args, response.model_dump(mode="json"), text)
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    from ..service import open_package
    from ..validation.validator import validate_package

    path = Path(args.package)
    # Any OKF bundle can be checked, also one that pdf2okf did not make.
    direct = path.is_dir() and (path / "index.md").is_file()
    report = validate_package(path if direct else open_package(args.package).path)
    data = report.model_dump(mode="json")

    def text() -> str:
        lines = [
            f"{'VALID' if report.valid else 'INVALID'}: {report.package}",
            f"  {report.errors} error(s), {report.warnings} warning(s)",
        ]
        lines += [f"  checked: {c}" for c in report.checks]
        lines += [f"  {i.severity.upper()} [{i.code}] {i.message}" for i in report.issues]
        return "\n".join(lines)

    if args.report:
        Path(args.report).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _emit(args, data, text)
    return 0 if report.valid and not (args.strict and report.warnings) else 1


def cmd_optimize(args: argparse.Namespace) -> int:
    from ..compiler.package import COMPACT_FILE
    from ..optimization.optimizer import optimize_package
    from ..service import open_package

    package = open_package(args.package)
    if args.token_budget is not None and args.token_budget < 100:
        raise InputError("The token budget must be at least 100.")
    report = optimize_package(package, args.tokenizer, args.token_budget)

    def text() -> str:
        lines = [f"Wrote {package.path / COMPACT_FILE}", *_token_lines(report), f"  {report.tokenizer.note}"]
        removed = [d for d in report.duplicates if d.removed]
        lines.append(
            f"Duplicates: {sum(len(d.duplicate_pages) for d in removed)} paragraph(s) removed, "
            f"{len(report.duplicates) - len(removed)} near-duplicate group(s) kept because numbers or meaning differ"
        )
        kept, total = report.preservation["values_kept"], report.preservation["values_in_source"]
        lines.append(f"Numbers and dates kept: {kept} of {total}")
        if report.omitted_chunk_ids:
            lines.append(
                f"Left out to meet the budget: {len(report.omitted_chunk_ids)} chunk(s); "
                "the full text (read --full) has everything"
            )
        elif report.missing_values:
            lines.append(f"Not in the compact text: {', '.join(report.missing_values[:10])}")
        lines.append("Context windows:")
        lines += [f"  {c.window:>9,}  {c.recommendation}" for c in report.context_recommendations]
        return "\n".join(lines)

    _emit(args, report.model_dump(mode="json"), text)
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    from ..service import library_stats

    data = library_stats()

    def text() -> str:
        if not data["documents"]:
            return "No documents yet. Start with: pdf2okf convert <file.pdf>"
        t = data["totals"]
        lines = [f"{t['documents']} document(s), {t['pages']} page(s), {t['facts']} facts in {data['library']}"]
        if t["raw_tokens"] and len(t["tokenizers"]) == 1:
            change = (t["compact_tokens"] - t["raw_tokens"]) / t["raw_tokens"] * 100
            lines.append(
                f"Raw text {t['raw_tokens']:,} tokens, compact text {t['compact_tokens']:,} ({change:+.0f}%), "
                f"measured with {t['tokenizers'][0]}"
            )
        for d in data["documents"]:
            lines.append(
                f"  {d['document_id']}  {d['title']}  [{d['document_type']}, {d['language']}, {d['page_count']} p., "
                f"{d['facts']} facts, {d['status']}]"
            )
        lines += [f"Note: {n}" for n in data.get("notes", [])]
        failed = [h for h in data["history"] if h["outcome"] == "failed"]
        lines += [f"Failed: {h['source']} ({h['message']})" for h in failed[:5]]
        return "\n".join(lines)

    _emit(args, data, text)
    return 0


def cmd_read(args: argparse.Namespace) -> int:
    from ..service import open_package, read_part

    pages = args.page or (None, None)
    print(read_part(open_package(args.package), args.section, pages[0], pages[1], args.chunk, args.table, args.whole))
    return 0


def cmd_index(args: argparse.Namespace) -> int:
    from ..compiler.package import OkfPackage
    from ..retrieval.library import Library

    with Library() as library:
        if args.remove:
            print(f"Removed {library.remove(args.package)} from the library. The bundle itself was not deleted.")
        else:
            package = OkfPackage(args.package)
            library.add(package)
            print(f"Indexed {package.manifest.title} ({package.manifest.document_id})")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """What works on this machine."""
    import pymupdf

    from ..ocr.tesseract import find_tesseract, installed_languages, version

    tesseract = find_tesseract()
    data: dict[str, Any] = {
        "pdf2okf": __version__,
        "okf_version": OKF_VERSION,
        "python": sys.version.split()[0],
        "pymupdf": str(pymupdf.VersionBind),
        "sqlite": sqlite3.sqlite_version,
        "data_folder": str(data_home()),
        "tesseract": version(tesseract) if tesseract else None,
        "ocr_languages": len(installed_languages(tesseract)) if tesseract else 0,
        "extras": {
            n: find_spec(m) is not None
            for n, m in (
                ("docling", "docling"),
                ("tiktoken", "tiktoken"),
                ("anthropic", "anthropic"),
                ("openai", "openai"),
                ("qdrant", "qdrant_client"),
                ("mcp", "mcp"),
            )
        },
    }

    def text() -> str:
        lines = [f"  {k:<14} {v}" for k, v in data.items() if k not in ("extras", "ocr_languages", "tesseract")]
        lines.append(
            f"  {'ocr':<14} "
            + (
                f"tesseract {data['tesseract']}, {data['ocr_languages']} languages"
                if tesseract
                else "not available: scanned PDFs cannot be read until Tesseract is installed"
            )
        )
        lines += [
            f"  {n:<14} " + ("installed" if ok else f'optional, not installed (pip install "pdf2okf[{n}]")')
            for n, ok in data["extras"].items()
        ]
        return "\n".join(lines)

    _emit(args, data, text)
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    from ..dashboard.server import serve

    serve(args.port, open_browser=not args.no_browser)
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from ..mcp_server import run

    run()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pdf2okf", description="Convert PDFs to Open Knowledge Format (OKF) bundles.")
    parser.add_argument(
        "--version", action="version", version=f"pdf2okf {__version__} (Open Knowledge Format {OKF_VERSION})"
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-v", "--verbose", action="count", default=0, help="more messages (-vv for debugging)")
    common.add_argument("-q", "--quiet", action="store_const", const=-1, dest="verbose", help="errors only")
    common.add_argument("--log-json", action="store_true", help="write log messages as JSON lines")
    as_json = argparse.ArgumentParser(add_help=False)
    as_json.add_argument("--json", action="store_true", help="print the result as JSON")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    def add(
        name: str, run: Callable[[argparse.Namespace], int], text: str, json_output: bool = True
    ) -> argparse.ArgumentParser:
        sub = commands.add_parser(
            name, help=text, description=text, parents=[common, as_json] if json_output else [common]
        )
        sub.set_defaults(run=run, json=False)
        return sub

    p = add("convert", cmd_convert, "Convert PDFs to Open Knowledge Format bundles")
    p.add_argument("input", nargs="+", help="PDF file(s)")
    p.add_argument("-o", "--output", help="folder for the bundle, or a path ending in .okf (default: next to the PDF)")
    p.add_argument("-f", "--force", action="store_true", help="replace an existing bundle")
    p.add_argument("--engine", choices=("pymupdf", "docling"), help="extraction engine (default: pymupdf)")
    p.add_argument("--ocr", choices=("auto", "off", "force"), help="auto reads scanned pages only (default)")
    p.add_argument(
        "--ocr-lang",
        dest="ocr_languages",
        metavar="LANGS",
        help="Tesseract languages, e.g. eng+urd (default: eng)",
    )
    p.add_argument("--ocr-dpi", type=int, help="OCR resolution (default: 300)")
    p.add_argument("--language", help="document language code, if detection is wrong")
    p.add_argument("--type", dest="document_type", choices=DOCUMENT_TYPES, help="document type, if detection is wrong")
    p.add_argument("--token-budget", type=int, help="largest size of the compact text in tokens")
    p.add_argument("--chunk-tokens", type=int, help="preferred chunk size (default: 400)")
    p.add_argument("--max-chunk-tokens", type=int, help="largest chunk size (default: 800)")
    p.add_argument("--tokenizer", help="heuristic (default) or tiktoken:<encoding>")
    p.add_argument(
        "--llm",
        dest="llm_provider",
        metavar="PROVIDER",
        help="none (default), anthropic, openai or ollama. All but ollama send document text to that service",
    )
    p.add_argument("--llm-model", help="model name")
    p.add_argument("--llm-max-chunks", type=int, help="limit LLM calls to the most important chunks")
    p.add_argument(
        "--no-original",
        dest="include_original",
        action="store_const",
        const=False,
        help="do not copy the PDF into the bundle",
    )
    p.add_argument(
        "--no-optimize",
        dest="optimize",
        action="store_const",
        const=False,
        help="skip the compact text and the token report",
    )
    p.add_argument("--no-index", action="store_true", help="do not add the document to the search library")
    p.add_argument("--max-file-mb", type=int, help=f"size limit (default: {DEFAULT_MAX_FILE_MB})")
    p.add_argument("--max-pages", type=int, help=f"page limit (default: {DEFAULT_MAX_PAGES})")

    package_help = "bundle folder, or the ID, file name or title of a converted document"
    p = add("inspect", cmd_inspect, "Show what is in a bundle")
    p.add_argument("package", help=package_help)
    p.add_argument("--all", action="store_true", help="list every section")

    p = add("search", cmd_search, "Search converted documents")
    p.add_argument("query")
    p.add_argument("--mode", choices=("fulltext", "keyword", "semantic"), default="fulltext")
    p.add_argument("-n", "--limit", type=int, default=5, help="number of results (default: 5)")
    p.add_argument("--bundle", dest="package", help="search only this bundle folder, without the library")
    p.add_argument("--document", help="ID, file name or part of the title")
    p.add_argument("--section", help="section ID or part of its title")
    p.add_argument("--page", type=_page_range, help="page or range, e.g. 5 or 5-8")
    p.add_argument("--type", choices=DOCUMENT_TYPES, help="document type")
    p.add_argument("--language", help="document language code")
    p.add_argument("--kind", choices=("text", "list", "table", "mixed"), help="kind of content")

    p = add("read", cmd_read, "Print one part of a document (default: the overview)", json_output=False)
    p.add_argument("package", help=package_help)
    part = p.add_mutually_exclusive_group()
    part.add_argument("--section", help="section ID, number or title")
    part.add_argument("--page", type=_page_range, help="page or range, as raw text")
    part.add_argument("--chunk", help="chunk ID")
    part.add_argument("--table", help="table ID")
    part.add_argument("--full", dest="whole", action="store_const", const="full", help="the whole text")
    part.add_argument("--compact", dest="whole", action="store_const", const="compact", help="without duplicates")

    p = add("validate", cmd_validate, "Check a bundle against the Open Knowledge Format and the source text")
    p.add_argument("package", help=package_help)
    p.add_argument("--strict", action="store_true", help="treat warnings as failures")
    p.add_argument("--report", metavar="FILE", help="also write the report as JSON")

    p = add("optimize", cmd_optimize, "Rebuild the compact text and measure tokens")
    p.add_argument("package", help=package_help)
    p.add_argument("--token-budget", type=int, help="largest size of the compact text in tokens")
    p.add_argument("--tokenizer", help="heuristic or tiktoken:<encoding> (default: as converted)")

    add("stats", cmd_stats, "Summarize the library")
    p = add(
        "index",
        cmd_index,
        "Add an existing bundle to the library, or remove a document from it",
        json_output=False,
    )
    p.add_argument("package", help="bundle folder (with --remove: ID, file name or title)")
    p.add_argument("--remove", action="store_true", help="forget the document; files are not deleted")
    add("doctor", cmd_doctor, "Show what is installed and working")
    p = add("dashboard", cmd_dashboard, "Open the local dashboard", json_output=False)
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true", help="only print the address")
    add("mcp", cmd_mcp, "Run the MCP server on stdin/stdout", json_output=False)
    return parser


def _print_error(exc: Pdf2OkfError) -> None:
    print(f"Error: {exc.message}", file=sys.stderr)
    if exc.hint:
        print(f"Hint: {exc.hint}", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # Windows consoles default to a legacy code page
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    configure(args.verbose, args.log_json or os.environ.get("PDF2OKF_LOG_JSON") == "1")
    try:
        return int(args.run(args))
    except Pdf2OkfError as exc:
        _print_error(exc)
        return 2 if isinstance(exc, InputError) else 3
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except BrokenPipeError:
        sys.stderr.close()
        return 0
    except Exception as exc:
        log.debug("unexpected failure", exc_info=True)
        print(f"Unexpected error: {type(exc).__name__}: {exc}\nRun again with -vv for details.", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())

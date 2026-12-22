from __future__ import annotations

import json
import re
import shutil

import pytest
import yaml
from jsonschema import Draft202012Validator

from conftest import needs_ocr
from pdf2okf.compiler.package import OkfPackage
from pdf2okf.config import ConvertOptions
from pdf2okf.errors import InputError, PackageError
from pdf2okf.optimization.optimizer import optimize_package
from pdf2okf.pipeline import convert
from pdf2okf.validation.schema import build_schema
from pdf2okf.validation.validator import validate_package


@pytest.fixture
def copy(company, tmp_path):
    target = tmp_path / "copy.okf"
    shutil.copytree(company.path, target)
    return target


def codes(path, severity="error"):
    return {i.code for i in validate_package(path).issues if i.severity == severity}


def change(path, name, edit):
    data = json.loads((path / name).read_text(encoding="utf-8"))
    edit(data)
    (path / name).write_text(json.dumps(data), encoding="utf-8")


# --- content -----------------------------------------------------------------------------------


def test_package_is_valid_and_matches_the_published_schema(company):
    report = validate_package(company.path)
    assert report.valid and not report.issues
    schema = build_schema()
    for name in (
        ".pdf2okf/manifest.json",
        ".pdf2okf/knowledge.json",
        ".pdf2okf/entities.json",
        ".pdf2okf/relationships.json",
        ".pdf2okf/index.json",
        ".pdf2okf/optimization.json",
    ):
        value = {name: json.loads(company.read_text(name))}
        Draft202012Validator(schema).validate(value)


def test_schema_file_is_current():
    from generate_schema import TARGET

    assert json.loads(TARGET.read_text(encoding="utf-8")) == build_schema()


def test_facts_carry_kind_page_section_and_verbatim_quote(company):
    facts = {f.statement: f for f in company.knowledge.facts}
    bankrupt = facts["A person who is an undischarged bankrupt must not act as a director."]
    assert (bankrupt.kind, bankrupt.source_page, bankrupt.origin) == ("prohibition", 1, "extracted")
    assert bankrupt.section == "2. Registration Requirements > 2.1 Directors"
    listed = next(f for s, f in facts.items() if "passport" in s)
    assert listed.statement.startswith("An applicant must submit") and len(listed.evidence) == 2
    row = next(f for f in facts.values() if f.kind == "table_row")
    assert "Online fee: USD 120" in row.statement and row.source_page == 2 and row.table_id == "tbl-0001"
    assert facts["Paper applications may take up to 20 working days."].uncertain


def test_entities_and_references(company):
    registry = next(e for e in company.entities.entities if e.name == "Examplia Business Registry")
    assert registry.aliases == ["EBR"] and registry.mention_count == 7
    sections = {s.id: s.title for s in company.index.sections}
    links = {(sections[r.source_id], sections.get(r.target_id)) for r in company.relationships.relationships
             if r.type == "references"}  # fmt: skip
    assert ("5. Annual Obligations", "2.1 Directors") in links


def concepts(root):
    """path -> (metadata, body) of every concept, read with a plain YAML parser."""
    result = {}
    for path in root.rglob("*.md"):
        name = path.relative_to(root).as_posix()
        if not name.startswith(".") and path.name not in ("index.md", "log.md"):
            _, head, body = path.read_text(encoding="utf-8").split("---\n", 2)
            result[name] = (yaml.safe_load(head), body)
    return result


def test_bundle_follows_the_open_knowledge_format(company):
    found = concepts(company.path)
    assert {m["type"] for m, _ in found.values()} == {
        "Document", "Document Section", "Table", "Definition", "Requirements", "Organization", "Law"}  # fmt: skip
    for name, (meta, body) in found.items():
        assert meta["title"] and meta["description"] and meta["generated"]["by"].startswith("pdf2okf/"), name
        assert "verified" not in meta, "a conversion is not a verification"
        assert {k for k in meta if k.startswith("x-")} == {k for k in meta if k.startswith("x-pdf2okf-")}
        cited = set(re.findall(r"(?<!\\)\[\^([^\]]+)\]", body))
        assert cited <= {s["id"] for s in meta["sources"]}, name
        for source in meta["sources"]:
            assert (company.path / source["resource"].split("#")[0].lstrip("/")).is_file()
        for target in re.findall(r"(?<!\\)\]\(([^)]+)\)", body):
            assert (company.path / name).parent.joinpath(target).resolve().is_file(), (name, target)
    for path in company.path.rglob("index.md"):
        assert path.read_text(encoding="utf-8").startswith("---\n") == (path.parent == company.path)
    assert 'okf_version: "0.3"' in company.read_text("index.md")
    assert not company.read_text("log.md").startswith("---")


def test_concepts_are_linked_and_cite_pages(company):
    found = concepts(company.path)
    meta, body = found["definitions/private-company.md"]
    assert meta["status"] == "draft" and "restricts the transfer of its shares" in body and "[^p1]" in body
    assert "../sections/2-1-directors.md" in body  # where the term is used
    assert meta["sources"][0]["resource"] == "/references/source.pdf#page=1"
    _, body = found["requirements/2-1-directors.md"]
    assert body.index("# Requirements") < body.index("# Prohibitions") < body.index("undischarged")
    _, body = found["sections/5-annual-obligations.md"]
    assert "(2-1-directors.md)" in body and "../organizations/examplia-business-registry.md" in body
    assert "USD 120" in found["tables/table-1-registration-fees.md"][1]


def test_replacing_a_bundle_keeps_its_log_and_refuses_to_drop_edits(pdfs, tmp_path):
    convert(pdfs / "image.pdf", tmp_path)
    package = convert(pdfs / "image.pdf", tmp_path, force=True).package
    log = package.read_text("log.md")
    assert "**Creation**" in log and "**Update**" in log and log.count("## ") == 1
    path = package.path / "document.md"
    path.write_text(path.read_text(encoding="utf-8") + "\nReviewed.\n", encoding="utf-8")
    assert "checksum" in codes(package.path)
    with pytest.raises(InputError, match="was edited"):
        convert(pdfs / "image.pdf", tmp_path, force=True)


def test_okf_checker(tmp_path):
    from pdf2okf.validation.okf import check_bundle

    def write(name, text):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")

    def found():
        return {(f.severity, f.code, f.file) for f in check_bundle(tmp_path)}

    write("index.md", '---\nokf_version: "0.3"\n---\n# A\n\n* [A](a/a.md) - x\n')
    write("a/a.md", "---\ntype: Metric\ngenerated: { by: x/1, at: 2026-01-01T00:00:00Z }\n---\nText\n")
    write("a/index.md", "# A\n")
    write("log.md", "# Log\n\n## 2026-01-01\n* x\n")
    write(".hidden/x.md", "---\nbroken")
    assert found() == set()
    assert validate_package(tmp_path).valid  # not made by pdf2okf, still checkable
    write("a/index.md", "---\ntitle: x\n---\n")
    write("log.md", "## yesterday\n")
    write("b.md", "---\ntype: [\n---\n")
    write("c.md", "---\ntype: A\ntype: B\n---\n")
    write("d.md", "no metadata")
    write("e.md", "---\ntype: A\nstatus: done\n---\n[x](../../secret) [y](nothing.md) claim[^z]\n")
    assert found() == {
        ("error", "okf-reserved-file", "a/index.md"),
        ("error", "okf-reserved-file", "log.md"),
        ("error", "okf-frontmatter", "b.md"),
        ("error", "okf-frontmatter", "c.md"),
        ("warning", "okf-not-a-concept", "d.md"),
        ("warning", "okf-field", "e.md"),
        ("warning", "okf-broken-link", "e.md"),
        ("warning", "okf-source", "e.md"),
    }


def test_file_names():
    from pdf2okf.compiler.concepts import FileNames

    names = FileNames()
    made = [names.new("a", t, "sec-1") for t in ("1. Fees & Costs", "1 fees costs", "Index", "CON", "公司", "Été")]
    assert made == [
        "a/1-fees-costs.md",
        "a/1-fees-costs-2.md",
        "a/index-1.md",
        "a/con-item.md",
        "a/sec-1.md",
        "a/ete.md",
    ]


def test_document_text_cannot_inject_markup(tmp_path):
    from conftest import PdfBuilder

    b = PdfBuilder()
    b.heading("1. Notes").text(
        "Text with <script>alert(1)</script> and <!-- page 9 --> and [here](../../x.md) and [^p7] inside of it."
    )
    package = convert(b.save(tmp_path / "x.pdf")).package
    text = package.read_text(".pdf2okf/full.md")
    text += package.read_text("sections/1-notes.md")
    assert "<script" not in text and "<!-- page 9" not in text
    report = validate_package(package.path)
    assert report.valid and not report.issues  # neither a link nor a footnote
    assert "<script>" in package.chunks[0].text  # data files keep the original


def test_same_pdf_gives_the_same_content(pdfs, tmp_path):
    a = convert(pdfs / "company.pdf", tmp_path / "a").package
    b = convert(pdfs / "company.pdf", tmp_path / "b").package
    for name in (
        ".pdf2okf/knowledge.json",
        ".pdf2okf/entities.json",
        ".pdf2okf/index.json",
        ".pdf2okf/chunks.jsonl",
        ".pdf2okf/compact.md",
    ):
        assert a.read_text(name) == b.read_text(name)


def test_large_pdf(large):
    assert large.manifest.page_count == 100 and large.manifest.counts.sections == 100
    assert {f.source_page for f in large.knowledge.facts} == set(range(1, 101))
    assert validate_package(large.path).valid


def test_multi_language_pdf(pdfs, tmp_path):
    package = convert(pdfs / "languages.pdf", tmp_path).package
    assert set(package.manifest.languages) == {"en", "zh", "fr"}
    assert "公司必须" in package.read_text(".pdf2okf/full.md")
    assert validate_package(package.path).valid


@pytest.mark.ocr
@needs_ocr
def test_ocr_lowers_fact_confidence(pdfs, tmp_path):
    package = convert(pdfs / "scan.pdf", tmp_path).package
    fact = next(f for f in package.knowledge.facts if "fire exits" in f.statement)
    assert fact.confidence < 0.9
    assert package.manifest.extraction.ocr_engine


def test_partial_package_says_so(pdfs, tmp_path):
    import pymupdf

    doc = pymupdf.open(str(pdfs / "image.pdf"))
    doc.insert_pdf(pymupdf.open(str(pdfs / "scan.pdf")))
    doc.save(str(tmp_path / "mixed.pdf"))
    package = convert(tmp_path / "mixed.pdf", options=ConvertOptions(ocr="off")).package
    assert package.manifest.status == "partial"
    assert "2" in package.manifest.warnings[0]
    report = validate_package(package.path)
    assert report.valid and {i.code for i in report.issues} == {"unread-page"}


# --- writing safely ------------------------------------------------------------------------------


def test_existing_output_is_protected(pdfs, tmp_path):
    convert(pdfs / "image.pdf", tmp_path)
    with pytest.raises(InputError, match="already exists"):
        convert(pdfs / "image.pdf", tmp_path)
    (tmp_path / "image.okf" / "my-notes.txt").write_text("keep me")
    with pytest.raises(InputError, match="did not create"):
        convert(pdfs / "image.pdf", tmp_path, force=True)
    (tmp_path / "image.okf" / "my-notes.txt").unlink()
    convert(pdfs / "image.pdf", tmp_path, force=True)

    (tmp_path / "company.okf").mkdir()
    with pytest.raises(InputError, match="not made by pdf2okf"):
        convert(pdfs / "company.pdf", tmp_path, force=True)


def test_failed_conversion_leaves_nothing_behind(pdfs, tmp_path):
    from pdf2okf.errors import ExtractionError

    with pytest.raises(ExtractionError):
        convert(pdfs / "scan.pdf", tmp_path, ConvertOptions(ocr="off"))
    assert list(tmp_path.iterdir()) == []


def test_original_can_be_left_out(pdfs, tmp_path):
    package = convert(pdfs / "company.pdf", tmp_path, ConvertOptions(include_original=False)).package
    assert not (package.path / "references").exists()
    assert validate_package(package.path).valid


# --- validation ----------------------------------------------------------------------------------


def test_invalid_json(copy):
    (copy / ".pdf2okf/knowledge.json").write_text("{not json", encoding="utf-8")
    assert "invalid-json" in codes(copy)


def test_missing_file(copy):
    (copy / "sections" / "1-introduction.md").unlink()
    assert {"missing-file", "missing-section"} <= codes(copy)


def test_schema_violation(copy):
    change(copy, ".pdf2okf/knowledge.json", lambda d: d["facts"][0].update(confidence=7))
    assert "schema" in codes(copy)


def test_fact_without_evidence_or_with_an_invented_quote(copy):
    change(
        copy,
        ".pdf2okf/knowledge.json",
        lambda d: d["facts"][0]["evidence"][0].update(quote="The moon is made of cheese."),
    )
    assert "missing-citation" in codes(copy)
    change(copy, ".pdf2okf/knowledge.json", lambda d: d["facts"][0].update(evidence=[]))
    assert "schema" in codes(copy)


def test_broken_references_and_duplicates(copy):
    def edit(data):
        data["facts"][0]["section_id"] = "sec-9999"
        data["facts"][2]["statement"] = data["facts"][1]["statement"]

    change(copy, ".pdf2okf/knowledge.json", edit)
    assert "broken-reference" in codes(copy)
    assert "duplicate-fact" in codes(copy, "warning")


def test_missing_page_and_wrong_metadata(copy):
    change(copy, ".pdf2okf/index.json", lambda d: d["pages"].pop())
    assert {"missing-page", "metadata", "checksum"} <= codes(copy)


def test_empty_package(copy):
    (copy / ".pdf2okf" / "chunks.jsonl").write_text("", encoding="utf-8")
    assert "empty-extraction" in codes(copy)


def test_table_quality(copy):
    change(copy, ".pdf2okf/index.json", lambda d: d["tables"][0].update(empty_cell_ratio=0.9))
    assert "table-quality" in codes(copy, "warning")


def test_paths_cannot_leave_the_package(copy, company):
    change(
        copy,
        ".pdf2okf/manifest.json",
        lambda d: d["files"].update({"../../secret": {"sha256": "0" * 64, "size_bytes": 1}}),
    )
    change(copy, ".pdf2okf/index.json", lambda d: d["sections"][0].update(file="../../secret"))
    assert "unsafe-path" in codes(copy)
    with pytest.raises(PackageError, match="outside"):
        company.file("../x")


def test_newer_major_version_is_refused_and_newer_minor_is_read(copy):
    change(copy, ".pdf2okf/manifest.json", lambda d: d.update(data_version="1.9.0", new_field=1))
    assert OkfPackage(copy).manifest.title
    change(copy, ".pdf2okf/manifest.json", lambda d: d.update(data_version="2.0.0"))
    with pytest.raises(PackageError, match=r"data version 2\.0\.0"):
        _ = OkfPackage(copy).manifest


def test_near_duplicates_with_different_details_are_not_merged():
    from pdf2okf.optimization.optimizer import Paragraph, find_duplicates

    base = "Every visitor to the site must show a valid passport to the guard at the main gate before entry is granted."
    texts = [base, base.replace("passport", "licence"), base.replace("must", "may"), base.replace("the main", "main")]
    paragraphs = [Paragraph(f"chk-{i}", 1, t, 25) for i, t in enumerate(texts)]
    find_duplicates(paragraphs)
    assert [p.repeats_page for p in paragraphs] == [None, None, None, 1]


# --- optimization --------------------------------------------------------------------------------


def test_duplicates_are_removed_but_differing_amounts_are_kept(pdfs, tmp_path):
    package = convert(pdfs / "duplicates.pdf", tmp_path).package
    compact = package.read_text(".pdf2okf/compact.md")
    assert compact.count("may not be copied, shared or published") == 1
    assert "[Repeats text on p. 1" in compact
    assert "USD 100" in compact and "USD 900" in compact
    groups = {(d.kind, d.removed) for d in package.optimization.duplicates}
    assert groups == {("exact", True), ("near", False)}


def test_all_rows_use_one_tokenizer_and_the_real_files(large):
    from pdf2okf.tokens import get_tokenizer

    report, count = large.optimization, get_tokenizer().count
    rows = {r.name: r for r in report.rows}
    assert rows["raw_text"].tokens == count("\n".join(large.raw_pages().values()))
    assert rows["full.md"].tokens == count(large.read_text(".pdf2okf/full.md"))
    assert rows["document.md"].tokens == count(large.read_text("document.md"))
    assert rows["search"].tokens < rows["raw_text"].tokens / 10
    assert report.tokenizer.exact is False
    assert report.preservation["values_kept"] == report.preservation["values_in_source"]


def test_budget_is_met_and_omissions_are_listed(large, tmp_path):
    target = tmp_path / "large.okf"
    shutil.copytree(large.path, target)
    package = OkfPackage(target)
    report = optimize_package(package, budget=2000)
    size = next(r.tokens for r in report.rows if r.name == "compact.md")
    assert 1000 < size <= 2000
    assert report.omitted_chunk_ids and "Partial text" in package.read_text(".pdf2okf/compact.md")
    assert validate_package(target).valid

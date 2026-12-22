from __future__ import annotations

import pymupdf
import pytest

from conftest import PdfBuilder, needs_ocr
from pdf2okf.config import ConvertOptions
from pdf2okf.errors import EncryptedPdfError, ExtractionError, InputError
from pdf2okf.extraction.base import get_engine
from pdf2okf.ocr.tesseract import parse_tsv


def extract(path, **options):
    return get_engine("pymupdf").extract(path, ConvertOptions(**options))


def blocks(document, kind):
    return [b for p in document.pages for b in p.blocks if b.kind == kind]


def test_text_pdf_keeps_title_hierarchy_lists_and_pages(pdfs):
    document = extract(pdfs / "company.pdf")
    assert document.title == "Company Registration Guide"
    headings = {b.text: (b.level, b.page) for b in blocks(document, "heading")}
    assert headings["1. Introduction"] == (1, 1)
    assert headings["1.1 Definitions"] == (2, 1)
    assert headings["5. Annual Obligations"] == (1, 2)
    assert len(blocks(document, "list_item")) == 4
    assert [p.status for p in document.pages] == ["ok", "ok"]


def test_table_cells_and_caption_from_previous_page(pdfs):
    (block,) = blocks(extract(pdfs / "company.pdf"), "table")
    assert block.table.header == ["Service", "Online fee", "Paper fee", "Processing time"]
    assert block.table.rows[0] == ["Private company registration", "USD 120", "USD 180", "5 working days"]
    assert block.table.caption == "Table 1: Registration fees"


def test_running_headers_and_page_numbers_are_removed_but_recorded(pdfs):
    document = extract(pdfs / "large.pdf")
    assert {r.text for r in document.running_lines} == {"Operations Handbook", "Page 1"}
    assert all(len(r.pages) == 100 for r in document.running_lines)
    assert not any("Operations Handbook" in b.text for p in document.pages for b in p.blocks)
    assert "Operations Handbook" in document.pages[5].raw_text


def test_margin_lines_that_differ_in_numbers_are_kept(tmp_path):
    b = PdfBuilder()
    for fee in (500, 700, 900):
        b.page.insert_text((60, 40), f"Fee: {fee}", fontsize=8)
        b.text(f"Body text for the tariff of {fee} units.")
        if fee != 900:
            b.new_page()
    document = extract(b.save(tmp_path / "fees.pdf"))
    text = " ".join(x.text for p in document.pages for x in p.blocks)
    assert all(f"Fee: {fee}" in text for fee in (500, 700, 900))


def test_two_columns_are_read_one_after_the_other(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    left = [f"Left column line {i} has several ordinary words in it" for i in range(8)]
    right = [f"Right column line {i} has several ordinary words too" for i in range(8)]
    page.insert_text((50, 100), left, fontsize=9)
    page.insert_text((320, 100), right, fontsize=9)
    doc.save(str(tmp_path / "columns.pdf"))
    text = " ".join(b.text for b in extract(tmp_path / "columns.pdf").pages[0].blocks)
    assert text.index("Left column line 7") < text.index("Right column line 0")


def test_rotated_margin_text_is_kept_but_is_no_title(tmp_path):
    b = PdfBuilder()
    b.text("A Study of Pumps", size=18, bold=True).text("Pumps move water. " * 12)
    b.page.insert_text((30, 600), "archive:1234 [stamp]", fontsize=26, rotate=90)
    document = extract(b.save(tmp_path / "stamp.pdf"))
    assert document.title == "A Study of Pumps"
    assert document.pages[0].blocks[0].text == "archive:1234 [stamp]"


def test_bold_lead_in_does_not_make_a_heading(tmp_path):
    b = PdfBuilder()
    b.heading("1. Steps").text("Ordinary text of the document follows here. " * 5)
    b.page.insert_text((60, 400), "2. Gather the information that is needed.", fontname="hebo", fontsize=11)
    b.page.insert_text((282, 400), "Examples of it are policies.", fontsize=11)
    assert [x.text for x in blocks(extract(b.save(tmp_path / "bold.pdf")), "heading")] == ["1. Steps"]


@pytest.mark.ocr
@needs_ocr
def test_scanned_pdf_is_read_by_ocr(pdfs):
    document = extract(pdfs / "scan.pdf")
    page = document.pages[0]
    assert page.status == "ocr" and page.ocr_confidence > 0.8
    assert "12 March 2025" in page.raw_text and "USD 250" in page.raw_text
    assert document.ocr_engine.startswith("tesseract")


def test_scanned_pdf_without_ocr_fails_with_advice(pdfs, monkeypatch):
    with pytest.raises(ExtractionError, match="scanned") as error:
        extract(pdfs / "scan.pdf", ocr="off")
    assert "Tesseract" in error.value.hint
    monkeypatch.setenv("PDF2OKF_TESSERACT", "/does/not/exist")
    with pytest.raises(ExtractionError, match="not found"):
        extract(pdfs / "scan.pdf")


def test_mixed_pdf_reports_the_unread_page(pdfs, tmp_path):
    doc = pymupdf.open(str(pdfs / "image.pdf"))
    doc.insert_pdf(pymupdf.open(str(pdfs / "scan.pdf")))
    doc.save(str(tmp_path / "mixed.pdf"))
    document = extract(tmp_path / "mixed.pdf", ocr="off")
    assert [p.status for p in document.pages] == ["ok", "needs_ocr"]


def test_images_do_not_disturb_text(pdfs):
    document = extract(pdfs / "image.pdf")
    assert document.pages[0].status == "ok"
    assert "pump assembly" in blocks(document, "paragraph")[0].text


def test_blank_page_is_recorded(pdfs, tmp_path):
    doc = pymupdf.open(str(pdfs / "company.pdf"))
    doc.new_page()
    doc.save(str(tmp_path / "blank.pdf"))
    assert extract(tmp_path / "blank.pdf").pages[-1].status == "blank"


def test_one_failing_page_does_not_lose_the_rest(pdfs, monkeypatch):
    from pdf2okf.extraction.reader import PageReader

    original = PageReader._read

    def broken(self, page, number):
        if number == 1:
            raise RuntimeError("bad stream")
        return original(self, page, number)

    monkeypatch.setattr(PageReader, "_read", broken)
    document = extract(pdfs / "company.pdf")
    assert document.pages[0].status == "failed" and "bad stream" in document.pages[0].error
    assert document.pages[1].status == "ok"


def test_truncated_pdf_is_repaired_or_refused_clearly(pdfs, tmp_path):
    data = (pdfs / "company.pdf").read_bytes()
    (tmp_path / "cut.pdf").write_bytes(data[: int(len(data) * 0.9)])
    try:
        document = extract(tmp_path / "cut.pdf")
    except ExtractionError as error:
        assert "cut.pdf" in error.message
    else:
        assert any("repaired" in w for w in document.warnings)


@pytest.mark.parametrize(
    ("content", "error"), [(b"", ExtractionError), (b"hello", InputError), (b"%PDF-1.7\ngarbage", ExtractionError)]
)
def test_unusable_files(tmp_path, content, error):
    (tmp_path / "bad.pdf").write_bytes(content)
    with pytest.raises(error):
        extract(tmp_path / "bad.pdf")


def test_encrypted_pdf_needs_the_password(pdfs, tmp_path):
    doc = pymupdf.open(str(pdfs / "company.pdf"))
    path = tmp_path / "locked.pdf"
    doc.save(str(path), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    with pytest.raises(EncryptedPdfError, match="encrypted"):
        extract(path)
    with pytest.raises(EncryptedPdfError, match="wrong"):
        extract(path, password="nope")
    assert extract(path, password="secret").title == "Company Registration Guide"


def test_limits(pdfs):
    with pytest.raises(InputError, match="pages; the limit"):
        extract(pdfs / "large.pdf", max_pages=5)


def test_embedded_files_and_javascript_are_reported_not_used(pdfs, tmp_path):
    doc = pymupdf.open(str(pdfs / "company.pdf"))
    doc.embfile_add("payload.exe", b"MZ")
    doc.xref_set_key(doc.pdf_catalog(), "OpenAction", "<</S/JavaScript/JS(app.alert\\(1\\))>>")
    doc.save(str(tmp_path / "active.pdf"))
    warnings = " ".join(extract(tmp_path / "active.pdf").warnings)
    assert "embedded file" in warnings and "JavaScript" in warnings


def test_ocr_table_parsing_is_deterministic():
    header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
    rows = ["5\t1\t1\t1\t1\t1\t100\t100\t50\t20\t90\tHello", "5\t1\t1\t1\t1\t2\t160\t100\t50\t20\t70\tworld"]
    result = parse_tsv("\n".join([header, *rows, "4\t1\t1\t1\t2\t0\t0\t0\t0\t0\t-1\t"]), 0.5)
    assert result.text == "Hello world" and result.confidence == 0.8
    assert result.lines[0].bbox == (50.0, 50.0, 105.0, 60.0)


@pytest.mark.docling
def test_docling_engine(pdfs):
    pytest.importorskip("docling")
    document = get_engine("docling").extract(pdfs / "company.pdf", ConvertOptions(engine="docling"))
    assert [p.status for p in document.pages] == ["ok", "ok"]
    assert "2.1 Directors" in [b.text for b in blocks(document, "heading")]
    (table,) = blocks(document, "table")
    assert table.page == 2 and any("USD 120" in row for row in table.table.rows)

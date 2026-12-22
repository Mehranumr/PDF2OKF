from __future__ import annotations

import os
import sys
from pathlib import Path

import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from sample_pdfs import PdfBuilder, company_registration, scanned

from pdf2okf.config import ConvertOptions
from pdf2okf.ocr.tesseract import find_tesseract
from pdf2okf.pipeline import convert

needs_ocr = pytest.mark.skipif(find_tesseract() is None, reason="Tesseract is not installed")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No test may touch the real library, or reach a provider with real credentials."""
    monkeypatch.setenv("PDF2OKF_HOME", str(tmp_path / "home"))
    for name in [
        n for n in os.environ if n.startswith(("ANTHROPIC_", "OPENAI_", "OLLAMA_", "PDF2OKF_LLM", "PDF2OKF_EMB"))
    ]:
        monkeypatch.delenv(name)


@pytest.fixture(scope="session")
def pdfs(tmp_path_factory):
    folder = tmp_path_factory.mktemp("pdfs")
    company_registration(folder / "company.pdf")
    scanned(folder / "scan.pdf")

    b = PdfBuilder("Duplicates")
    notice = (
        "This document is confidential and may not be copied, shared or published without the written "
        "consent of the publisher named on the cover page."
    )
    b.heading("1. First").text(notice).text("The standard fee is USD 100 and is payable within 30 days of the invoice.")
    b.heading("2. Second").text(notice).text(
        "The standard fee is USD 900 and is payable within 30 days of the invoice."
    )
    b.heading("3. Third").text(notice).text("Unique closing words appear here about gardens and rivers.")
    b.save(folder / "duplicates.pdf")

    b = PdfBuilder("Large", header="Operations Handbook", page_numbers=True)
    for chapter in range(1, 101):
        if chapter > 1:
            b.new_page()
        b.heading(f"{chapter}. Procedure {chapter}")
        for step in range(1, 7):
            b.text(
                f"Step {step} of procedure {chapter} must be completed within {chapter + step} days. "
                f"The operator records reading {chapter * 1000 + step} in the log before leaving the station."
            )
    b.save(folder / "large.pdf")

    b = PdfBuilder("Image")
    b.heading("1. Diagram").text("The diagram below shows the pump assembly and must be kept with the machine.")
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 120), False)
    pixmap.set_rect(pixmap.irect, (40, 120, 200))
    b.page.insert_image(pymupdf.Rect(60, 250, 400, 450), stream=pixmap.tobytes("png"))
    b.save(folder / "image.pdf")

    # Built-in PDF fonts for Chinese and Greek/Cyrillic-capable text keep this independent of the system.
    doc = pymupdf.open()
    pages = {
        "helv": "The company must register before it starts trading. The fee is due within 30 days of the notice.",
        "china-s": "公司必须在开始营业之前注册。申请必须在三十天内提交。费用为五百元。",
        "helv2": "La société doit être enregistrée avant de commencer son activité. Les frais sont dus dans les "
        "trente jours qui suivent la date de la décision.",
    }
    for font, text in pages.items():
        doc.new_page().insert_textbox(pymupdf.Rect(60, 60, 535, 700), text, fontname=font.replace("2", ""), fontsize=11)
    doc.save(str(folder / "languages.pdf"))
    doc.close()
    return folder


@pytest.fixture(scope="session")
def company(pdfs, tmp_path_factory):
    """A converted package, shared read-only. Tests that change it must copy it."""
    return convert(pdfs / "company.pdf", tmp_path_factory.mktemp("okf"), ConvertOptions()).package


@pytest.fixture(scope="session")
def large(pdfs, tmp_path_factory):
    return convert(pdfs / "large.pdf", tmp_path_factory.mktemp("okf"), ConvertOptions()).package

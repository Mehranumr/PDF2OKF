"""Build the sample PDFs used by the examples and the test suite. All content is fictional."""

from __future__ import annotations

import sys
from pathlib import Path

import pymupdf

WIDTH, HEIGHT, MARGIN = 595, 842, 60
DATE = "D:20250101000000Z"


class PdfBuilder:
    """Lays text out top to bottom with the built-in PDF fonts, so output needs no system fonts."""

    def __init__(self, title: str = "", header: str | None = None, page_numbers: bool = False) -> None:
        self.doc = pymupdf.open()
        self.title, self.header, self.page_numbers = title, header, page_numbers
        self.new_page()

    def new_page(self) -> None:
        self.page = self.doc.new_page(width=WIDTH, height=HEIGHT)
        self.y = 90.0
        if self.header:
            self.page.insert_text((MARGIN, 40), self.header, fontsize=8)
        if self.page_numbers:
            self.page.insert_text((WIDTH / 2 - 10, HEIGHT - 30), f"Page {self.doc.page_count}", fontsize=8)

    def _wrap(self, text: str, size: float, font: str, width: float) -> list[str]:
        lines, current = [], ""
        for word in text.split():
            candidate = f"{current} {word}".strip()
            if current and pymupdf.get_text_length(candidate, fontname=font, fontsize=size) > width:
                lines.append(current)
                current = word
            else:
                current = candidate
        return [*lines, current]

    def text(
        self,
        text: str,
        size: float = 11,
        bold: bool = False,
        gap: float = 9,
        indent: float = 0,
        font: str | None = None,
    ) -> PdfBuilder:
        name = font or ("hebo" if bold else "helv")
        lines = self._wrap(text, size, name, WIDTH - 2 * MARGIN - indent)
        height = len(lines) * size * 1.25
        if self.y + height > HEIGHT - 70:
            self.new_page()
        self.page.insert_text((MARGIN + indent, self.y + size), lines, fontname=name, fontsize=size, lineheight=1.25)
        self.y += height + gap
        return self

    def heading(self, text: str, size: float = 14) -> PdfBuilder:
        self.y += 6
        return self.text(text, size=size, bold=True)

    def table(self, rows: list[list[str]], widths: list[int] | None = None) -> PdfBuilder:
        widths = widths or [(WIDTH - 2 * MARGIN) // len(rows[0])] * len(rows[0])
        if self.y + 20 * len(rows) > HEIGHT - 70:
            self.new_page()
        for r, row in enumerate(rows):
            x = float(MARGIN)
            for width, cell in zip(widths, row, strict=True):
                self.page.draw_rect(pymupdf.Rect(x, self.y, x + width, self.y + 20), width=0.7)
                self.page.insert_text((x + 4, self.y + 14), cell, fontname="hebo" if r == 0 else "helv", fontsize=9.5)
                x += width
            self.y += 20
        self.y += 14
        return self

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.doc.set_metadata(
            {"title": self.title, "creationDate": DATE, "modDate": DATE, "producer": "", "creator": ""}
        )
        self.doc.save(str(path), garbage=3, deflate=True, no_new_id=True)
        self.doc.close()
        return path


def company_registration(path: Path) -> Path:
    b = PdfBuilder("Company Registration Guide", "Republic of Examplia - Business Registry", page_numbers=True)
    b.text("Company Registration Guide", size=22, bold=True, gap=14)
    b.text(
        "Issued by the Examplia Business Registry (EBR) on 15 January 2025. This guide explains how to "
        "register a private company under the Companies Act, 2017."
    )
    b.heading("1. Introduction")
    b.text(
        "The Examplia Business Registry (EBR) maintains the national register of companies. Every company "
        "must be registered before it starts trading. Section 4 lists the fees that apply."
    )
    b.heading("1.1 Definitions", size=12)
    b.text(
        '"Private company" means a company that restricts the transfer of its shares and has no more than '
        '50 members. "Beneficial owner" means a natural person who holds, directly or indirectly, at least '
        "25% of the voting rights."
    )
    b.text("Registered office means the address in Examplia to which official notices are sent.")
    b.heading("2. Registration Requirements")
    b.text("An applicant must submit the following documents:")
    for item in (
        "a) a completed application form EBR-1;",
        "b) the memorandum and articles of association;",
        "c) a copy of the passport of each director;",
        "d) proof of the registered office address.",
    ):
        b.text(item, indent=14, gap=4)
    b.text(
        "The application must be filed within 30 days of the date of incorporation. A company shall not use "
        "a name that is identical to the name of an existing company. An applicant may request a name check "
        "before filing."
    )
    b.heading("2.1 Directors", size=12)
    b.text(
        "A private company must have at least one director who is a natural person aged 18 or over. "
        "A person who is an undischarged bankrupt must not act as a director."
    )
    b.heading("3. Processing Time")
    b.text(
        "Online applications are usually processed within 5 working days. Paper applications may take up to "
        "20 working days. The EBR may refuse an application that is incomplete."
    )
    b.heading("4. Fees")
    b.text("The fees below apply from 1 February 2025. Fees are not refundable.")
    b.text("Table 1: Registration fees", size=10, gap=4)
    b.table(
        [
            ["Service", "Online fee", "Paper fee", "Processing time"],
            ["Private company registration", "USD 120", "USD 180", "5 working days"],
            ["Name reservation", "USD 15", "USD 25", "1 working day"],
            ["Certified copy", "USD 10", "USD 20", "2 working days"],
        ],
        [175, 90, 90, 120],
    )
    b.heading("5. Annual Obligations")
    b.text(
        "Every registered company must file an annual return by 31 March each year. A late return incurs a "
        "penalty of USD 50 for each month of delay, up to a maximum of USD 600."
    )
    b.text(
        "The company must notify the EBR within 14 days of any change to its directors, its registered office "
        "or its beneficial owners. See Section 2.1 for the rules on directors."
    )
    b.heading("6. Contact")
    b.text(
        "Questions can be sent to help@ebr.example or submitted at https://www.ebr.example/contact. "
        "Fees are not refundable."
    )
    return b.save(path)


def scanned(path: Path) -> Path:
    """The text exists only as a picture, like a photocopied letter."""
    source = PdfBuilder()
    source.text("NOTICE OF INSPECTION", size=22, bold=True, gap=16)
    source.text(
        "The safety inspector will visit the warehouse on 12 March 2025. All fire exits must remain "
        "clear at all times. Staff must present an identity card on request.",
        size=14,
    )
    source.text("The inspection fee is USD 250 and is payable within 30 days.", size=14)
    image = source.page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY).tobytes("png")
    target = PdfBuilder("Scan")
    target.page.insert_image(target.page.rect, stream=image)
    return target.save(path)


SAMPLES = {"company-registration.pdf": company_registration, "scanned-notice.pdf": scanned}


def main() -> int:
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "examples"
    for name, build in SAMPLES.items():
        print(build(folder / name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

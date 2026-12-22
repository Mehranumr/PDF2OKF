from __future__ import annotations

import pytest

from pdf2okf.chunking.semantic import build_chunks
from pdf2okf.extraction.ir import Block, ExtractedDocument, PageData
from pdf2okf.intelligence.entities import find_acronyms, find_entities, normalize_date, normalize_money
from pdf2okf.intelligence.facts import classify_sentence
from pdf2okf.intelligence.language import detect
from pdf2okf.intelligence.sections import build_sections
from pdf2okf.textutil import clean, is_garbled, join_lines, loose, split_sentences
from pdf2okf.tokens import get_tokenizer


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Every applicant must submit a form.", "requirement"),
        ("Staff shall not disclose passwords.", "prohibition"),
        ("The holder may request a copy.", "permission"),
        ('"Permit" means a written approval.', "definition"),
        ("The fee is USD 50.", "numeric"),
        ("The rules changed on 3 May 2024.", "date"),
        ("The meeting took place in May.", None),
        ("Birds sing in the morning.", None),
    ],
)
def test_sentence_kinds(text, kind):
    assert classify_sentence(text)[0] == kind


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("15 January 2025", "2025-01-15"),
        ("March 3rd, 2024", "2024-03-03"),
        ("May 2024", "2024-05"),
        ("13/02/2025", "2025-02-13"),
        ("03/04/2025", None),
        ("31 March", None),
        ("2024-13-01", None),
    ],
)
def test_dates_are_normalized_only_when_unambiguous(text, value):
    assert normalize_date(text) == value


def test_money_is_normalized_only_when_the_currency_is_known():
    assert normalize_money("USD 1,250.50") == "USD 1250.50"
    assert normalize_money("PKR 2 million") == "PKR 2000000"
    assert normalize_money("$500") is None


def test_entities():
    found = {(f.type, f.name) for f in find_entities(
        "Under the Companies Act, 2017 the Securities and Exchange Commission charged Acme Widgets Ltd. 15% of "
        "EUR 2,000 on 1 June 2025, following ISO 27001:2022. Write to info@acme.example."
    )}  # fmt: skip
    assert {
        ("law", "Companies Act, 2017"), ("organization", "Securities and Exchange Commission"),
        ("organization", "Acme Widgets Ltd."), ("percentage", "15%"), ("money", "EUR 2,000"),
        ("date", "1 June 2025"), ("standard", "ISO 27001:2022"), ("email", "info@acme.example"),
    } <= found  # fmt: skip


def test_institute_names_are_whole_and_report_numbers_are_not_quantities():
    text = "The National Institute of Standards and Technology published IR 8286A. A 12 V supply and a 5 A fuse."
    found = {(f.type, f.name) for f in find_entities(text)}
    assert ("organization", "National Institute of Standards and Technology") in found
    assert {name for kind, name in found if kind == "quantity"} == {"12 V", "5 A"}


def test_acronyms_must_match_their_initials():
    assert find_acronyms("The World Health Organization (WHO) and the Main Office (XYZ)") == [
        ("World Health Organization", "WHO")
    ]


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("The company must be registered before it starts and that is the rule for all.", "en"),
        ("La société doit être enregistrée avant que les frais ne soient dus par le client.", "fr"),
        ("公司必须在开始营业之前注册。申请必须提交。", "zh"),
        ("کمپنی کو کاروبار شروع کرنے سے پہلے رجسٹر ہونا چاہیے", "ur"),
        ("Компания должна быть зарегистрирована", "ru"),
        ("42", "und"),
    ],
)
def test_language(text, code):
    assert detect(text) == code


def test_sentences_survive_abbreviations_and_other_scripts():
    assert split_sentences("See Sec. 5 of the Act. It costs approx. 5.5 dollars. He left.") == [
        "See Sec. 5 of the Act.", "It costs approx. 5.5 dollars.", "He left.",
    ]  # fmt: skip
    assert split_sentences("这是。那是。") == ["这是。", "那是。"]


def test_text_cleanup():
    assert join_lines(["The regis-", "tration of", "ISO-", "9001"]) == "The registration of ISO- 9001"
    assert clean("safe\u202eevil\u200b") == "safeevil"
    assert loose("Regis-\ntration  FEE") == loose("registration fee")
    assert is_garbled("\ufffd" * 30) and not is_garbled("An ordinary sentence of text.")


def make_sections(*texts, second_page=None):
    page = PageData(1, "ok")
    page.blocks = [Block("heading", "1. Topic", 1, level=1, number="1"), *(Block("paragraph", t, 1) for t in texts)]
    pages = [page]
    if second_page:
        pages.append(PageData(2, "ok", blocks=[Block("paragraph", second_page, 2)]))
    return build_sections(ExtractedDocument(pages, "test", "1"))


def test_sentence_across_a_page_break_cites_both_pages():
    (section,) = make_sections("The applicant must pay the fee before the", second_page="end of the month. Then rest.")
    (passage,) = section.passages
    assert passage.quotes(0, passage.text.index(". ") + 1) == [
        (1, "The applicant must pay the fee before the"), (2, "end of the month."),
    ]  # fmt: skip


def test_chunks_cut_at_the_topic_change_not_at_a_size():
    fees = "The registration fee covers the registration form and the fee receipt for registration. " * 3
    garden = "Roses need water and sunlight while garden soil feeds the roses in the garden. " * 3
    sections = make_sections(fees, fees.replace("covers", "includes"), garden, garden.replace("need", "want"))
    chunks = build_chunks(sections, "doc-0", "x.pdf", get_tokenizer(), target=150, limit=400)
    assert len(chunks) == 2
    assert "Roses" not in chunks[0].text and "registration" not in chunks[1].text


def test_long_paragraph_is_split_at_sentences_within_the_limit():
    text = " ".join(f"Sentence number {i} talks about item {i}." for i in range(200))
    chunks = build_chunks(make_sections(text), "doc-0", "x.pdf", get_tokenizer(), target=100, limit=200)
    assert all(c.token_count <= 200 and c.text.endswith(".") for c in chunks)
    assert " ".join(c.text.replace("\n\n", " ") for c in chunks) == text


def test_text_without_spaces_still_respects_the_limit():
    chunks = build_chunks(make_sections("公" * 3000), "doc-0", "x.pdf", get_tokenizer(), target=100, limit=200)
    assert all(c.token_count <= 210 for c in chunks)
    assert sum(c.text.count("公") for c in chunks) == 3000


def test_token_estimate_is_labelled_and_tracks_the_real_count():
    heuristic = get_tokenizer("heuristic")
    assert heuristic.info.exact is False
    assert heuristic.count("") == 0
    tiktoken = pytest.importorskip("tiktoken")
    text = "Every registered company must file an annual return by 31 March each year. " * 20
    try:
        real = len(tiktoken.get_encoding("o200k_base").encode(text))
    except Exception:
        pytest.skip("the vocabulary cannot be downloaded")
    assert abs(heuristic.count(text) - real) / real < 0.2

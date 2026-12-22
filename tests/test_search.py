from __future__ import annotations

import shutil

import pytest

from pdf2okf.compiler.package import OkfPackage
from pdf2okf.errors import InputError
from pdf2okf.pipeline import convert
from pdf2okf.retrieval.library import Library, SearchFilters


@pytest.fixture
def library(company, large):
    with Library() as value:
        value.add(company)
        value.add(large)
        yield value


def test_hit_has_everything_needed_to_cite(library, company):
    hit = library.search("beneficial owner voting rights").hits[0]
    assert hit.document == "company.pdf" and hit.page_start == 1 and hit.score == 1.0
    assert hit.section == "1. Introduction > 1.1 Definitions"
    assert "25%" in hit.content
    assert hit.source == f"okf://{company.manifest.document_id}/{hit.chunk_id}#page=1"


def test_stemming_and_exact_keywords(library):
    assert library.search("directors registering").hits
    assert library.search("passports").hits
    assert not library.search("passports", "keyword").hits
    assert library.search("passport", "keyword").hits


def test_falls_back_to_any_word_and_says_so(library):
    response = library.search("bankrupt zebra")
    assert response.match == "any" and response.notes and "bankrupt" in response.hits[0].content
    assert not library.search("zebra").hits


def test_filters(library):
    assert {
        h.document for h in library.search("must", filters=SearchFilters(document="company.pdf"), limit=20).hits
    } == {"company.pdf"}
    hits = library.search("operator", filters=SearchFilters(page=40, page_to=41), limit=20).hits
    assert {h.page_start for h in hits} == {40, 41}
    assert library.search("fee", filters=SearchFilters(kind="mixed")).hits[0].section == "4. Fees"
    assert library.search("director", filters=SearchFilters(section="2.1 Directors")).hits[0].section_id == "sec-0005"
    assert not library.search("fee", filters=SearchFilters(section="100%")).hits


@pytest.mark.parametrize(
    "query", ['"unclosed', "a* OR b", "NEAR(x y)", "fee'; DROP TABLE documents", "col:fee", "-fee"]
)
def test_query_syntax_is_never_interpreted(library, query):
    library.search(query)
    assert len(library.documents()) == 2


def test_empty_query_and_unknown_document(library):
    with pytest.raises(InputError, match="no searchable"):
        library.search("?!")
    with pytest.raises(InputError, match="No document"):
        library.search("fee", filters=SearchFilters(document="nothing"))


def test_chinese_text_can_be_searched(pdfs, tmp_path):
    package = convert(pdfs / "languages.pdf", tmp_path).package
    assert "公司必须" in Library.memory(package).search("营业").hits[0].content


def test_library_follows_changes_on_disk(pdfs, tmp_path):
    package = convert(pdfs / "company.pdf", tmp_path).package
    with Library() as library:
        library.add(package)
        convert(pdfs / "company.pdf", tmp_path, force=True)
        assert not library.search("passport").notes
        shutil.rmtree(package.path)
        response = library.search("passport")
        assert response.hits and "missing" in response.notes[0]
        library.remove("company.pdf")
        assert not library.documents()


def test_reindexing_does_not_duplicate(library, company):
    library.add(OkfPackage(company.path))
    assert len(library.search("undischarged bankrupt", limit=20).hits) == 1


class FakeEmbedder:
    """Two dimensions: about money, about people."""

    name = "fake:tiny"

    def __init__(self):
        self.calls = 0

    def embed(self, texts):
        self.calls += len(texts)
        return [[1.0 + t.lower().count("fee") * 5, 1.0 + t.lower().count("director") * 5] for t in texts]


def test_semantic_search_with_embedded_qdrant(company):
    qdrant = pytest.importorskip("qdrant_client")
    from pdf2okf.retrieval.semantic import SemanticIndex, semantic_search

    embedder = FakeEmbedder()
    index = SemanticIndex(embedder, qdrant.QdrantClient(":memory:"))
    with Library() as library:
        library.add(company)
        response = semantic_search(library, "director", SearchFilters(), 1, [], 1, index)
        assert "director" in response.hits[0].content and response.match == "similarity"
        before = embedder.calls
        semantic_search(library, "fee", SearchFilters(), 1, [], 1, index)
        assert embedder.calls == before + 1  # only the query; chunks are not embedded again


def test_semantic_search_explains_missing_setup(library):
    with pytest.raises(InputError) as error:
        library.search("fee", "semantic")
    assert "PDF2OKF_EMBEDDER" in error.value.hint

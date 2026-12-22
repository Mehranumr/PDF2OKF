"""Optional semantic search with Qdrant (embedded by default) and a local or hosted embedder.

PDF2OKF_EMBEDDER chooses the model: ``ollama:<model>`` keeps text on the machine, ``openai:<model>``
sends every indexed chunk to OpenAI.
"""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Protocol

from ..config import data_home
from ..errors import InputError, MissingDependencyError, ProviderError
from ..providers.ollama_provider import ollama_post

if TYPE_CHECKING:
    from .library import Library, SearchFilters, SearchResponse

BATCH = 32
_NAMESPACE = uuid.UUID("6f1f6a0e-6a0b-4d55-9d0c-0f0a8c0d7b11")


class Embedder(Protocol):
    name: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class OllamaEmbedder:
    def __init__(self, model: str) -> None:
        self.model, self.name = model, f"ollama:{model}"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = ollama_post("/api/embed", {"model": self.model, "input": list(texts)}).get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise ProviderError("Ollama returned no embeddings.", hint=f"Is {self.model} an embedding model?")
        return vectors


class OpenAIEmbedder:
    def __init__(self, model: str) -> None:
        try:
            import openai
        except ImportError as exc:
            raise MissingDependencyError("OpenAI embeddings", "openai") from exc
        self.model, self.name = model, f"openai:{model}"
        self._error = openai.OpenAIError
        try:
            self._client = openai.OpenAI()
        except openai.OpenAIError as exc:
            raise ProviderError(f"No usable OpenAI credentials: {exc}", hint="Set OPENAI_API_KEY.") from exc

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        try:
            return [d.embedding for d in self._client.embeddings.create(model=self.model, input=list(texts)).data]
        except self._error as exc:
            raise ProviderError(f"OpenAI embeddings failed: {exc}") from exc


def get_embedder() -> Embedder:
    value = os.environ.get("PDF2OKF_EMBEDDER", "")
    kind, _, model = value.partition(":")
    if kind == "ollama" and model:
        return OllamaEmbedder(model)
    if kind == "openai" and model:
        return OpenAIEmbedder(model)
    raise InputError(
        "Semantic search needs an embedding model.",
        hint="Set PDF2OKF_EMBEDDER, for example ollama:nomic-embed-text.",
    )


class SemanticIndex:
    def __init__(self, embedder: Embedder, client: Any = None) -> None:
        try:
            from qdrant_client import QdrantClient, models
        except ImportError as exc:
            raise MissingDependencyError("Semantic search", "qdrant") from exc
        self._models = models
        self.embedder = embedder
        self._owned = client is None
        if client is None:
            url = os.environ.get("PDF2OKF_QDRANT_URL")
            try:
                client = (
                    QdrantClient(url=url, api_key=os.environ.get("PDF2OKF_QDRANT_API_KEY"))
                    if url
                    else QdrantClient(path=str(data_home() / "qdrant"))
                )
            except Exception as exc:
                raise ProviderError(
                    f"Qdrant could not be opened: {exc}",
                    hint="The embedded database allows one process at a time.",
                ) from exc
        self.client = client
        self.collection = "pdf2okf_" + re.sub(r"\W+", "_", embedder.name)

    def close(self) -> None:
        if self._owned:
            self.client.close()

    def _filter(self, **values: str) -> Any:
        m = self._models
        return m.Filter(must=[m.FieldCondition(key=k, match=m.MatchValue(value=v)) for k, v in values.items()])

    def sync(self, library: Library) -> None:
        """Embed documents that are new or changed."""
        m = self._models
        exists = self.client.collection_exists(self.collection)
        for document in library.db.execute("SELECT document_id, stamp FROM documents").fetchall():
            document_id, stamp = document["document_id"], document["stamp"]
            if (
                exists
                and self.client.count(
                    self.collection, count_filter=self._filter(document_id=document_id, stamp=stamp)
                ).count
            ):
                continue
            rows = library.db.execute(
                "SELECT chunk_id, section, text FROM chunks WHERE document_id = ?", (document_id,)
            ).fetchall()
            points = []
            for start in range(0, len(rows), BATCH):
                batch = rows[start : start + BATCH]
                vectors = self.embedder.embed([f"{r['section']}\n{r['text']}" for r in batch])
                points += [
                    m.PointStruct(
                        id=str(uuid.uuid5(_NAMESPACE, f"{document_id}/{r['chunk_id']}")),
                        vector=v,
                        payload={"document_id": document_id, "chunk_id": r["chunk_id"], "stamp": stamp},
                    )
                    for r, v in zip(batch, vectors, strict=True)
                ]
            if not points:
                continue
            if not exists:
                self.client.create_collection(
                    self.collection,
                    vectors_config=m.VectorParams(size=len(points[0].vector), distance=m.Distance.COSINE),
                )
                exists = True
            self.client.delete(
                self.collection,
                points_selector=m.FilterSelector(filter=self._filter(document_id=document_id)),
            )
            self.client.upsert(self.collection, points=points)

    def query(self, text: str, limit: int) -> list[tuple[str, str, float]]:
        if not self.client.collection_exists(self.collection):
            return []
        found = self.client.query_points(self.collection, query=self.embedder.embed([text])[0], limit=limit).points
        return [(p.payload["document_id"], p.payload["chunk_id"], float(p.score)) for p in found]


def semantic_search(
    library: Library,
    query: str,
    filters: SearchFilters,
    limit: int,
    notes: list[str],
    total: int,
    index: SemanticIndex | None = None,
) -> SearchResponse:
    from .library import SearchResponse

    own = index is None
    index = index or SemanticIndex(get_embedder())
    try:
        index.sync(library)
        ranked = index.query(query, limit * 20)
    finally:
        if own:
            index.close()
    where, values = library._conditions(filters)
    hits = []
    for document_id, chunk_id, score in ranked:
        row = library.db.execute(
            "SELECT c.*, d.title, d.filename, d.package FROM chunks c JOIN documents d USING (document_id) "
            "WHERE c.document_id = ? AND c.chunk_id = ?" + "".join(f" AND {w}" for w in where),
            [document_id, chunk_id, *values],
        ).fetchone()
        if row:
            hits.append(library.hit(row, max(score, 0.0)))
        if len(hits) == limit:
            break
    return SearchResponse(
        query=query, mode="semantic", match="similarity", hits=hits, documents_searched=total, notes=notes
    )

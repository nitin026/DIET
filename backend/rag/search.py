"""Hybrid search: top 10 by embedding and by BM25, merged by reciprocal rank fusion, re-ranked by
a cross-encoder, top 5 returned with citations."""

from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path

import numpy as np

from backend.models.rag import Chunk, Citation, SearchHit
from backend.rag.index import (
    INDEX_DIR,
    CrossEncoderReranker,
    Embedder,
    LoadedIndex,
    Reranker,
    SentenceTransformerEmbedder,
    embedder_spec,
    load_index,
    rag_models,
    rerank_text,
    tokens,
)

CANDIDATES = 10  # taken from each of the two searches
RRF_K = 60  # the usual constant from the reciprocal rank fusion paper
RESULTS = 5
_FACT_OR_ROW = ("verified_fact", "row")


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[int]], k: int = RRF_K
) -> list[tuple[int, float]]:
    """Merge ranked lists of ids. An id's score is the sum of 1 / (k + rank) over the lists."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))


def citation(chunk: Chunk) -> Citation:
    return Citation(
        doc=chunk.doc,
        pdf_page=chunk.first_page,
        last_pdf_page=chunk.last_page,
        printed_page=chunk.printed_page,
        heading=chunk.heading,
        other_pdf_pages=chunk.other_pdf_pages,
    )


class Searcher:
    def __init__(self, index: LoadedIndex, embedder: Embedder, reranker: Reranker) -> None:
        self._index = index
        self._embedder = embedder
        self._reranker = reranker
        self._whole_tables = {c.id: c.text for c in index.chunks if c.kind == "table"}

    def search(self, query: str, top: int = RESULTS) -> list[SearchHit]:
        query = query.strip()
        if not query:
            return []
        index = self._index
        dense = self._dense(query)
        sparse = self._sparse(query)
        merged = reciprocal_rank_fusion([dense, sparse])
        if not merged:
            return []
        ids = [chunk_id for chunk_id, _ in merged]
        scores = self._reranker.score(query, [rerank_text(index.searchable[i]) for i in ids])
        ranked = sorted(zip(ids, scores, strict=True), key=lambda pair: (-pair[1], pair[0]))
        ranked = self._facts_before_rows(ranked)
        whole_tables = self._whole_tables
        hits = []
        for chunk_id, score in ranked[:top]:
            chunk = index.searchable[chunk_id]
            hits.append(
                SearchHit(
                    text=chunk.text,
                    kind=chunk.kind,
                    constant_key=chunk.constant_key,
                    table_text=whole_tables.get(chunk.table_id)
                    if chunk.table_id is not None
                    else None,
                    citation=citation(chunk),
                    score=round(score, 4),
                    dense_rank=dense.index(chunk_id) + 1 if chunk_id in dense else None,
                    bm25_rank=sparse.index(chunk_id) + 1 if chunk_id in sparse else None,
                )
            )
        return hits

    def _facts_before_rows(self, ranked: list[tuple[int, float]]) -> list[tuple[int, float]]:
        """A verified fact is never ranked below a raw table row.

        The places held by facts and rows are filled facts first, each group in its own score
        order; other chunks stay where they are."""
        kinds = self._index.searchable
        slots = [i for i, (cid, _) in enumerate(ranked) if kinds[cid].kind in _FACT_OR_ROW]
        ordered = sorted(
            (ranked[i] for i in slots), key=lambda p: kinds[p[0]].kind != "verified_fact"
        )  # stable: keeps the score order inside each group
        result = list(ranked)
        for slot, item in zip(slots, ordered, strict=True):
            result[slot] = item
        return result

    def _dense(self, query: str) -> list[int]:
        vector = self._embedder.embed_query(query)
        _, found = self._index.faiss.search(vector, CANDIDATES)
        return [int(i) for i in found[0] if i >= 0]

    def _sparse(self, query: str) -> list[int]:
        words = tokens(query)
        if not words:
            return []
        scores = np.asarray(self._index.bm25.get_scores(words))
        order = np.argsort(-scores, kind="stable")[:CANDIDATES]
        return [int(i) for i in order if scores[i] > 0]


@lru_cache
def get_searcher(index_dir: Path = INDEX_DIR) -> Searcher:
    models = rag_models()
    return Searcher(
        load_index(index_dir, models),
        SentenceTransformerEmbedder(embedder_spec()),
        CrossEncoderReranker(models["reranker"]),
    )

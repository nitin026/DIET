"""Compare embedding models on the guideline search: recall@5, index build time, query latency.

    uv run python scripts/compare_embedders.py [minilm bge-base e5-base bge-m3] [--force]

The chunks are the ones already in data/index/chunks.jsonl, so the chunker is the same for every
model. Each model's index goes to data/index_compare/<key>/ (a winner can be copied to data/index/).
One result file per model in data/index_compare/<key>.json; finished models are skipped.
"""

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.models.rag import Chunk, SearchHit
from backend.rag.index import (
    INDEX_DIR,
    CrossEncoderReranker,
    SentenceTransformerEmbedder,
    build_index,
    embedder_spec,
    load_index,
    rag_models,
)
from backend.rag.ingest import DOCS_DIR
from backend.rag.search import Searcher
from evals.rag_eval import evaluate, load_questions

OUT = INDEX_DIR.parent / "index_compare"
DEFAULT = ["minilm", "bge-base", "e5-base", "bge-m3"]


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def run_one(key: str, chunks: list[Chunk], reranker: CrossEncoderReranker) -> dict[str, object]:
    spec = embedder_spec(key)
    started = time.perf_counter()
    embedder = SentenceTransformerEmbedder(spec)
    load_seconds = time.perf_counter() - started

    models = rag_models(key)
    started = time.perf_counter()
    meta = build_index(chunks, embedder, models, DOCS_DIR, OUT / key)
    build_seconds = time.perf_counter() - started

    searcher = Searcher(load_index(OUT / key, models), embedder, reranker)
    questions = load_questions()
    searcher.search(questions[0].question)  # warm-up, not timed
    search_times, embed_times = [], []
    for q in questions:
        t = time.perf_counter()
        embedder.embed_query(q.question)
        embed_times.append(time.perf_counter() - t)
    report = evaluate(TimedSearcher(searcher, search_times), questions)["all"]
    return {
        "key": key,
        "model": spec.id,
        "chunks": meta["chunks"],
        "dimension": meta["dimension"],
        "recall_at_5": round(report.recall, 4),
        "hits": report.hits,
        "mrr": round(report.mrr, 4),
        "by_doc": {d: [sum(r), len(r)] for d, r in report.by_doc.items()},
        "misses": [q.id for q, _ in report.misses],
        "model_load_s": round(load_seconds, 1),
        "build_s": round(build_seconds, 1),
        "query_embed_ms_median": round(statistics.median(embed_times) * 1000, 1),
        "search_ms_median": round(statistics.median(search_times) * 1000, 1),
        "search_ms_p95": round(percentile(search_times, 0.95) * 1000, 1),
    }


class TimedSearcher:
    """Wraps a Searcher and records how long each search takes."""

    def __init__(self, searcher: Searcher, sink: list[float]) -> None:
        self._searcher = searcher
        self._sink = sink

    def search(self, query: str, top: int = 5) -> list[SearchHit]:
        started = time.perf_counter()
        hits = self._searcher.search(query, top)
        self._sink.append(time.perf_counter() - started)
        return hits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("keys", nargs="*", default=DEFAULT)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    with (INDEX_DIR / "chunks.jsonl").open(encoding="utf-8") as handle:
        chunks = [Chunk.model_validate_json(line) for line in handle if line.strip()]
    print(f"{len(chunks)} chunks (frozen)", flush=True)
    reranker = CrossEncoderReranker(rag_models()["reranker"])
    OUT.mkdir(parents=True, exist_ok=True)
    for key in args.keys:
        result_path = OUT / f"{key}.json"
        if result_path.exists() and not args.force:
            print(f"{key}: done already", flush=True)
            continue
        result = run_one(key, chunks, reranker)
        result_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

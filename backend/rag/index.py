"""Build, save and load the search index: FAISS (embeddings) and BM25 (words), in data/index/.

Saved files: chunks.jsonl, faiss.index and meta.json. BM25 is rebuilt from the chunk text when the
index is loaded (a few seconds at most), so no pickle file is ever read.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import faiss
import numpy as np
import yaml
from numpy.typing import NDArray
from rank_bm25 import BM25Okapi

from backend.models.rag import Chunk
from backend.rag.facts import CONSTANTS_PATH, constants_hash
from backend.settings import MODELS_CONFIG_PATH, REPO_ROOT

INDEX_DIR = REPO_ROOT / "data" / "index"
CACHE_DIR = INDEX_DIR.parent / "embed_cache"  # vectors by text: a rebuild embeds only what changed
EMBED_TABLE_CHARS = 1000  # the embedder reads about 256 tokens: a table is embedded by its labels

Vectors = NDArray[np.float32]


class RagIndexError(RuntimeError):
    """The saved index is missing or was built with other models or other source files."""


class Embedder(Protocol):
    def embed_passages(self, texts: list[str]) -> Vectors: ...

    def embed_query(self, text: str) -> Vectors: ...


class Reranker(Protocol):
    def score(self, query: str, texts: list[str]) -> list[float]: ...


@dataclass(frozen=True)
class EmbedderSpec:
    key: str
    id: str
    query_prefix: str = ""
    passage_prefix: str = ""
    max_seq_length: int = 256

    def as_meta(self) -> dict[str, str]:
        return {
            "embedder": self.id,
            "query_prefix": self.query_prefix,
            "passage_prefix": self.passage_prefix,
            "max_seq_length": str(self.max_seq_length),
        }


def embedder_spec(key: str | None = None, path: Path = MODELS_CONFIG_PATH) -> EmbedderSpec:
    section = yaml.safe_load(path.read_text(encoding="utf-8"))["rag"]
    key = key or str(section["embedder"])
    entry = section["embedders"][key]
    return EmbedderSpec(
        key=key,
        id=str(entry["id"]),
        query_prefix=str(entry.get("query_prefix", "")),
        passage_prefix=str(entry.get("passage_prefix", "")),
        max_seq_length=int(entry.get("max_seq_length", 256)),
    )


def rag_models(key: str | None = None, path: Path = MODELS_CONFIG_PATH) -> dict[str, str]:
    """What an index is built with; saved in meta.json and compared at load time."""
    reranker = str(yaml.safe_load(path.read_text(encoding="utf-8"))["rag"]["reranker"])
    return {**embedder_spec(key, path).as_meta(), "reranker": reranker}


class SentenceTransformerEmbedder:
    def __init__(self, spec: EmbedderSpec) -> None:
        from sentence_transformers import SentenceTransformer

        self._spec = spec
        self._model = SentenceTransformer(spec.id)
        self._model.max_seq_length = spec.max_seq_length

    def _encode(self, texts: list[str]) -> Vectors:
        vectors = self._model.encode(
            texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False
        )
        return np.asarray(vectors, dtype=np.float32)

    def embed_passages(self, texts: list[str]) -> Vectors:
        return self._encode([self._spec.passage_prefix + t for t in texts])

    def embed_query(self, text: str) -> Vectors:
        return self._encode([self._spec.query_prefix + text])


class CrossEncoderReranker:
    def __init__(self, model_id: str) -> None:
        from sentence_transformers import CrossEncoder

        self._model = CrossEncoder(model_id)

    def score(self, query: str, texts: list[str]) -> list[float]:
        return [float(s) for s in self._model.predict([(query, t) for t in texts])]


# --- text the models see -----------------------------------------------------------------------

_STOP = frozenset(
    {"a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have", "in", "is"}
    | {"it", "of", "on", "or", "that", "the", "this", "to", "was", "were", "with", "per"}
    | {"what", "which", "how", "many", "much", "should", "does", "do", "can", "who", "when"}
    | {"why", "i", "we", "you", "my", "me", "about", "eat", "eaten", "need", "needed", "there"}
)
# Words for the same unit, so "grams" in a question finds "g" in a table.
_UNITS = {
    "gram": "g", "gm": "g", "milligram": "mg", "microgram": "ug", "\u00b5g": "ug",
    "\u03bcg": "ug", "kilocalorie": "kcal", "calorie": "kcal", "kilojoule": "kj",
    "kilogram": "kg", "litre": "l", "liter": "l", "millilitre": "ml",
}  # fmt: skip
_TOKEN = re.compile(r"[a-z]+|\d+(?:[.,]\d+)*")


def _stem(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    return _UNITS.get(word, word)


def tokens(text: str) -> list[str]:
    """Lower-case words and numbers; plurals and unit names are made alike."""
    return [_stem(t) for t in _TOKEN.findall(text.lower()) if t not in _STOP]


_NUMERIC = re.compile(
    r"^[~\u00b1<>\u2265\u2264(\[]*[-\u2013]?\d[\d.,]*(?:\u00b1[\d.]+)?[)\]%*]*[a-z]{0,2}$"
)


def table_labels(text: str) -> str:
    """The words of a table without its numbers: what the rows and columns are about."""
    rows = []
    for line in text.splitlines():
        words = [w for w in line.split() if not _NUMERIC.match(w)]
        if words:
            rows.append(" ".join(words))
    return " | ".join(rows)


def embed_text(chunk: Chunk) -> str:
    """What the embedder reads. A prose chunk starts with where it comes from: "doc > heading"."""
    if chunk.kind in ("row", "verified_fact"):
        return chunk.text  # a sentence that already names the document and the table
    if chunk.kind == "table":
        body = table_labels(chunk.text)[:EMBED_TABLE_CHARS]
        return f"{chunk.heading}\n{body}" if chunk.heading else body
    where = f"{chunk.doc} > {chunk.heading}" if chunk.heading else chunk.doc
    return f"{where}\n{chunk.text}"


def bm25_text(chunk: Chunk) -> str:
    if chunk.kind in ("row", "verified_fact"):
        return chunk.text
    return f"{chunk.heading or ''} {chunk.text}"


def rerank_text(chunk: Chunk) -> str:
    if chunk.kind in ("row", "verified_fact"):
        return chunk.text
    body = table_labels(chunk.text) if chunk.kind == "table" else chunk.text
    return f"{chunk.heading}\n{body}" if chunk.heading else body


# --- build and load ----------------------------------------------------------------------------


def _sources(docs_dir: Path) -> dict[str, dict[str, Any]]:
    found = {}
    for pdf in sorted(docs_dir.glob("*.pdf")):
        digest = hashlib.sha256()
        with pdf.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        found[pdf.name] = {"bytes": pdf.stat().st_size, "sha256": digest.hexdigest()}
    return found


def embed_cached(
    embedder: Embedder, texts: list[str], models: dict[str, str], cache_dir: Path | None
) -> Vectors:
    """Embed texts, reusing vectors already computed for the same text with the same model, so a
    rebuild only embeds chunks that changed."""
    if cache_dir is None:
        return embedder.embed_passages(texts)
    key = hashlib.sha256(json.dumps(models, sort_keys=True).encode()).hexdigest()[:16]
    path = cache_dir / f"embeddings-{key}.npz"
    known: dict[str, Vectors] = {}
    if path.exists():
        with np.load(path) as data:
            known = {h: v for h, v in zip(data["hashes"].tolist(), data["vectors"], strict=True)}
    hashes = [hashlib.sha256(t.encode()).hexdigest() for t in texts]
    missing = sorted({h: t for h, t in zip(hashes, texts, strict=True) if h not in known}.items())
    if missing:
        new = embedder.embed_passages([t for _, t in missing])
        known.update({h: v for (h, _), v in zip(missing, new, strict=True)})
        cache_dir.mkdir(parents=True, exist_ok=True)
        keep = sorted(set(hashes))
        np.savez(path, hashes=np.array(keep), vectors=np.stack([known[h] for h in keep]))
    return np.stack([known[h] for h in hashes]).astype(np.float32)


def build_index(
    chunks: list[Chunk],
    embedder: Embedder,
    models: dict[str, str],
    docs_dir: Path,
    out_dir: Path = INDEX_DIR,
    cache_dir: Path | None = None,
    constants_path: Path = CONSTANTS_PATH,
) -> dict[str, Any]:
    if not chunks:
        raise RagIndexError("no chunks to index")
    searchable = [c for c in chunks if c.searchable]
    vectors = embed_cached(embedder, [embed_text(c) for c in searchable], models, cache_dir)
    index = faiss.IndexFlatIP(vectors.shape[1])  # inner product of unit vectors = cosine
    index.add(vectors)
    out_dir.mkdir(parents=True, exist_ok=True)
    faiss.write_index(index, str(out_dir / "faiss.index"))
    with (out_dir / "chunks.jsonl").open("w", encoding="utf-8") as handle:
        for chunk in chunks:
            handle.write(chunk.model_dump_json() + "\n")
    meta = {
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "chunks": len(chunks),
        "searchable": len(searchable),
        "constants_sha256": constants_hash(constants_path),
        "dimension": int(vectors.shape[1]),
        "models": models,
        "sources": _sources(docs_dir),
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


@dataclass(frozen=True)
class LoadedIndex:
    chunks: list[Chunk]  # every chunk, including whole tables that are only shown with their rows
    searchable: list[Chunk]  # the ones in `faiss` and `bm25`, in the same order
    faiss: Any
    bm25: BM25Okapi
    meta: dict[str, Any]


def load_index(
    out_dir: Path = INDEX_DIR,
    models: dict[str, str] | None = None,
    constants_path: Path = CONSTANTS_PATH,
) -> LoadedIndex:
    try:
        meta = json.loads((out_dir / "meta.json").read_text(encoding="utf-8"))
        with (out_dir / "chunks.jsonl").open(encoding="utf-8") as handle:
            chunks = [Chunk.model_validate_json(line) for line in handle if line.strip()]
        index = faiss.read_index(str(out_dir / "faiss.index"))
    except (OSError, ValueError) as error:
        raise RagIndexError(
            f"No usable index in {out_dir}. Build it with: uv run python scripts/build_rag_index.py"
        ) from error
    if models is not None and meta["models"] != models:
        raise RagIndexError("The index was built with other models. Rebuild it.")
    if meta.get("constants_sha256") != constants_hash(constants_path):
        raise RagIndexError(
            "icmr_constants.yaml changed after the index was built, so its verified facts are "
            "out of date. Rebuild with: make index"
        )
    searchable = [c for c in chunks if c.searchable]
    if index.ntotal != len(searchable) or meta["chunks"] != len(chunks):
        raise RagIndexError("The index files do not match each other. Rebuild it.")
    bm25 = BM25Okapi([tokens(bm25_text(c)) for c in searchable])
    return LoadedIndex(chunks, searchable, index, bm25, meta)

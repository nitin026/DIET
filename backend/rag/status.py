"""Is the search index usable? Cheap to ask, so /health and /api/chat can ask on every call.

A missing or stale index never stops the app from starting. It makes /api/chat answer with a clear
error, and /health report it, until `make index` has been run.
"""

import json
import logging
from functools import lru_cache
from pathlib import Path

from backend.rag.facts import CONSTANTS_PATH, constants_hash
from backend.rag.index import (
    INDEX_DIR,
    CrossEncoderReranker,
    Embedder,
    RagIndexError,
    Reranker,
    SentenceTransformerEmbedder,
    embedder_spec,
    load_index,
    rag_models,
)
from backend.rag.search import Searcher

logger = logging.getLogger(__name__)

INDEX_NEEDS_REBUILD = "search index needs rebuilding: run make index"


def index_problem(index_dir: Path = INDEX_DIR, constants_path: Path = CONSTANTS_PATH) -> str | None:
    """None when the saved index matches the models and the constants file; else the fixed message.

    The reason is logged, in words that name no user data."""
    try:
        meta = json.loads((index_dir / "meta.json").read_text(encoding="utf-8"))
        missing = [n for n in ("chunks.jsonl", "faiss.index") if not (index_dir / n).is_file()]
        if missing:
            reason = f"missing {', '.join(missing)}"
        elif meta.get("models") != rag_models():
            reason = "built with other models"
        elif meta.get("constants_sha256") != constants_hash(constants_path):
            reason = "icmr_constants.yaml changed after the build"
        else:
            return None
    except (OSError, ValueError, KeyError, AttributeError) as error:
        reason = f"cannot read meta.json ({type(error).__name__})"
    logger.warning("Search index is not usable: %s", reason)
    return INDEX_NEEDS_REBUILD


@lru_cache
def _embedder() -> Embedder:
    return SentenceTransformerEmbedder(embedder_spec())


@lru_cache
def _reranker() -> Reranker:
    return CrossEncoderReranker(rag_models()["reranker"])


_searchers: dict[str, Searcher] = {}


def current_searcher(index_dir: Path = INDEX_DIR) -> Searcher:
    """The searcher for the index on disk now. After `make index` the next call loads the new
    index (the model files are kept). Raises RagIndexError with the fixed message when unusable."""
    if index_problem(index_dir) is not None:
        raise RagIndexError(INDEX_NEEDS_REBUILD)
    try:
        built_at = str(
            json.loads((index_dir / "meta.json").read_text(encoding="utf-8"))["built_at"]
        )
        if built_at not in _searchers:
            index = load_index(index_dir, rag_models())
            _searchers.clear()
            _searchers[built_at] = Searcher(index, _embedder(), _reranker())
    except (OSError, ValueError, KeyError, RagIndexError) as error:
        raise RagIndexError(INDEX_NEEDS_REBUILD) from error
    return _searchers[built_at]

"""Rebuild the guideline search index from the PDFs in docs/icmr/.

    uv run python scripts/build_rag_index.py [--no-ocr]

Reads the PDFs (pypdf; OCR only for pages with no text), cuts them into chunks, embeds them and
writes data/index/. Takes a few minutes. The model files are downloaded the first time.
"""

import argparse
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.rag.facts import add_facts
from backend.rag.index import (
    CACHE_DIR,
    INDEX_DIR,
    SentenceTransformerEmbedder,
    build_index,
    embedder_spec,
    rag_models,
)
from backend.rag.ingest import DOCS_DIR, ingest_all, make_ocr


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-ocr", action="store_true", help="skip OCR of pages with no text")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")

    started = time.time()
    chunks, report = ingest_all(DOCS_DIR, None if args.no_ocr else make_ocr())
    chunks = add_facts(chunks)  # sentences from icmr_constants.yaml, rebuilt every time
    print(f"verified facts: {sum(c.kind == 'verified_fact' for c in chunks)}")
    for name, numbers in report.items():
        print(f"{name}: {numbers}")
    models = rag_models()
    meta = build_index(
        chunks, SentenceTransformerEmbedder(embedder_spec()), models, DOCS_DIR, INDEX_DIR, CACHE_DIR
    )
    print(f"Indexed {meta['chunks']} chunks into {INDEX_DIR} in {time.time() - started:.0f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

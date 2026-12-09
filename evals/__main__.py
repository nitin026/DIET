"""Entry point for `make eval`: runs the guideline-search recall eval."""

import sys

from evals.rag_eval import run

sys.exit(run())

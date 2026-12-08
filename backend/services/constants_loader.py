"""Read the constants file. Kept outside the engine so the engine stays free of I/O."""

from functools import lru_cache
from pathlib import Path

import yaml

from backend.services.nutrition import Constants

CONSTANTS_PATH = Path(__file__).resolve().parents[1] / "data" / "icmr_constants.yaml"


@lru_cache
def load_constants(path: Path = CONSTANTS_PATH) -> Constants:
    return Constants(yaml.safe_load(path.read_text(encoding="utf-8")))

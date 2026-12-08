"""Input limits for the profile model, read once from the constants file."""

from pathlib import Path

import yaml

_DATA = yaml.safe_load((Path(__file__).parent / "icmr_constants.yaml").read_text(encoding="utf-8"))
_DEFAULTS = {e["key"]: e["value"] for e in _DATA["project_defaults"] if "sex" not in e}


def input_range(field: str) -> tuple[int, int]:
    """Lowest and highest accepted value for a profile field."""
    if field == "age":
        return int(_DEFAULTS["minimum_age"]), int(_DEFAULTS["maximum_age"])
    limits = _DEFAULTS[f"input_range_{field}"]
    return int(limits["minimum"]), int(limits["maximum"])

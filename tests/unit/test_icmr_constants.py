"""Structure checks for the constants file. Values are verified by the nutrition-auditor."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DATA = yaml.safe_load(
    (ROOT / "backend" / "data" / "icmr_constants.yaml").read_text(encoding="utf-8")
)
ENTRIES = DATA["constants"]


def test_every_entry_has_required_fields():
    for entry in ENTRIES:
        assert {"key", "value", "unit", "applies_to", "source"} <= entry.keys(), entry
        assert {"sex", "age_band", "physiological_state"} <= entry["applies_to"].keys(), entry


def test_sourced_entries_have_value_document_section_and_page():
    for entry in ENTRIES:
        source = entry["source"]
        if source == "NOT FOUND":
            assert entry["value"] is None, entry
            continue
        assert entry["value"] is not None, entry
        assert source["document"] in DATA["documents"], entry
        assert source["section"] and source["page"] and source["pdf_page"], entry


def test_no_duplicate_key_for_the_same_group():
    seen = set()
    for entry in ENTRIES:
        group = sorted((k, str(v)) for k, v in entry["applies_to"].items())
        identity = (entry["key"], tuple(group))
        assert identity not in seen, identity
        seen.add(identity)


def test_conflicts_are_explained():
    for entry in ENTRIES:
        if "status" in entry:
            assert entry["status"] == "conflict" and entry.get("note"), entry

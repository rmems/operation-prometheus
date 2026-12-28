import json
import random
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import Mock


def test_curate_is_invariant_to_record_order(monkeypatch, tmp_path):
    # The provider dependencies are optional and unused by the local curation stage.
    monkeypatch.setitem(sys.modules, "fsspec", Mock())
    monkeypatch.setitem(sys.modules, "pyarrow", Mock())
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", Mock())
    monkeypatch.setitem(sys.modules, "huggingface_hub", Mock())
    script = Path(__file__).resolve().parents[1] / "scripts/ingest_open_swe_traces.py"
    spec = spec_from_file_location("ingest_open_swe_traces", script)
    ingest = module_from_spec(spec)
    spec.loader.exec_module(ingest)

    curated_path = tmp_path / "curated.jsonl"
    sidecar_path = tmp_path / "sidecar.jsonl"
    monkeypatch.setattr(ingest, "CURATED_JSONL", curated_path)
    monkeypatch.setattr(ingest, "SIDECAR_JSONL", sidecar_path)
    monkeypatch.setattr(ingest, "FILTERED_JSONL", tmp_path / "filtered.jsonl")
    monkeypatch.setattr(ingest, "CURATED_PER_LANGUAGE", 3)

    records = [
        {
            "id": f"{language}-{number}",
            "repo": repo,
            "language": language,
            "base_oid": f"base-{number}",
        }
        for language in ("Python", "Rust")
        for number, repo in [
            (5, "Org/Alpha"),
            (2, "ORG/Beta"),
            (3, "org/alpha"),
            (4, "org/beta"),
            (1, "ORG/ALPHA"),
        ]
    ]
    shuffled = records.copy()
    random.Random(42).shuffle(shuffled)
    # Alpha and Beta each get one slot before Alpha gets the third slot.
    expected_ids = [
        f"{language}-{number}"
        for language in ("Python", "Rust")
        for number in (1, 2, 3)
    ]

    outputs = []
    for ordered in (records, list(reversed(records)), shuffled):
        monkeypatch.setattr(ingest, "stage_records", lambda: {"records": ordered})
        summary = ingest.stage_curate()
        assert summary["curated_by_language"] == {"Python": 3, "Rust": 3}
        curated = curated_path.read_bytes()
        sidecar = sidecar_path.read_bytes()
        assert [json.loads(line)["id"] for line in curated.splitlines()] == expected_ids
        assert [json.loads(line)["id"] for line in sidecar.splitlines()] == expected_ids
        outputs.append((curated, sidecar))

    assert outputs[0] == outputs[1] == outputs[2]

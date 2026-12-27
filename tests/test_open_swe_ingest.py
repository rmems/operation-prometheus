"""Replay the production Open-SWE stages using local Parquet inputs."""

import hashlib
import json
import socket
from pathlib import Path
from types import SimpleNamespace

import fsspec
import huggingface_hub
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import ingest_open_swe_traces as ingest

FIXTURE = Path(__file__).parent / "fixtures" / "open_swe_ingest"
SOURCE_FILE = "data/openhands/minimax_m25/swe-rebench-v2/fixture.parquet"
JOIN_FILE = "data/train-00000-of-00001.parquet"
HOLDOUT_FILE = "test/fixture.parquet"
SPLIT_DIGESTS = {
    "train": "b79a9846d84b1419ca04790c31269e2883d5c6e9aa625a9a5a7d597780df1c8b",
    "eval": "da8b7313ccce7caba9a998e4d6809e7b43ca8cc0227961edbba6b6ccd29513c3",
    "eval_only_swebench": "9910d51d4c033f90b7a0854a3fd18a1ede82cfb5e5e19e346c36019142104eb1",
}


@pytest.fixture
def offline_sources(tmp_path, monkeypatch):
    """Replace remote I/O with an exact request-to-fixture mapping."""
    attempts = []

    def deny_network(*args, **kwargs):
        attempts.append("socket or DNS")
        raise AssertionError("Network access during offline Open-SWE ingestion")

    for method in ("connect", "connect_ex", "sendto", "sendmsg"):
        monkeypatch.setattr(socket.socket, method, deny_network, raising=False)
    for method in (
        "getaddrinfo",
        "gethostbyname",
        "gethostbyname_ex",
        "gethostbyaddr",
        "getnameinfo",
    ):
        monkeypatch.setattr(socket, method, deny_network)

    inputs = json.loads((FIXTURE / "inputs.json").read_bytes())
    paths = {}
    for name, rows in inputs.items():
        path = tmp_path / f"{name}.parquet"
        pq.write_table(pa.Table.from_pylist(rows), path)
        paths[name] = path

    source = ("nvidia/Open-SWE-Traces", "4fa4c2ae9afc6b397bc50391d43450c79993c138")
    upstream = ("nebius/SWE-rebench-V2", "d7608f017a29ab256400ad4b73d5248d97204966")
    verified = (
        "princeton-nlp/SWE-bench_Verified",
        "c104f840cc67f8b6eec6f759ebc8b2693d585d4a",
    )
    lite = ("princeton-nlp/SWE-bench_Lite", "6ec7bb89b9342f664a54a6e0a6ea6501d3437cc2")
    listings = {source: SOURCE_FILE, verified: HOLDOUT_FILE, lite: HOLDOUT_FILE}
    downloads = {
        (*upstream, JOIN_FILE): paths["upstream"],
        (*verified, HOLDOUT_FILE): paths["verified"],
        (*lite, HOLDOUT_FILE): paths["lite"],
    }
    source_url = (
        f"https://huggingface.co/datasets/{source[0]}/resolve/{source[1]}/{SOURCE_FILE}"
    )

    def dataset_info(name, *, revision):
        name_on_hub = listings[name, revision]
        return SimpleNamespace(
            sha=revision, siblings=[SimpleNamespace(rfilename=name_on_hub)]
        )

    def download(name, filename, *, repo_type, revision):
        assert repo_type == "dataset"
        return downloads[name, revision, filename]

    def open_source(url):
        assert url == source_url
        return paths["source"].open("rb")

    def filesystem(protocol):
        assert protocol == "https"
        return SimpleNamespace(open=open_source)

    monkeypatch.setattr(
        huggingface_hub, "HfApi", lambda: SimpleNamespace(dataset_info=dataset_info)
    )
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)
    monkeypatch.setattr(fsspec, "filesystem", filesystem)
    # Older ingestion revisions bind the Hub functions when imported.
    if hasattr(ingest, "HfApi"):
        monkeypatch.setattr(ingest, "HfApi", huggingface_hub.HfApi)
        monkeypatch.setattr(ingest, "hf_hub_download", download)
    yield
    assert not attempts, "Ingestion attempted network access"


def replay(directory, monkeypatch):
    with monkeypatch.context() as run:
        run.setattr(ingest, "RAW_DIR", directory)
        run.setattr(ingest, "CURATED_PER_LANGUAGE", 2)
        for name in (
            "CENSUS_PATH",
            "LIGHT_ROWS_JSONL",
            "UPSTREAM_PATH",
            "CANDIDATES_PATH",
            "RECORDS_PATH",
            "FILTERED_JSONL",
            "CURATED_JSONL",
            "SIDECAR_JSONL",
            "REPORT_PATH",
        ):
            run.setattr(ingest, name, directory / getattr(ingest, name).name)
        assert ingest.main(["--stage", "all"]) == 0
        return tuple(
            path.read_bytes()
            for path in (
                ingest.FILTERED_JSONL,
                ingest.CURATED_JSONL,
                ingest.SIDECAR_JSONL,
                ingest.REPORT_PATH,
            )
        )


def check_split_digests(split, expected):
    actual = {
        bucket: hashlib.sha256(
            "".join(f"{repo}\n" for repo in repos).encode("utf-8")
        ).hexdigest()
        for bucket, repos in split.items()
    }
    assert actual == expected, "Split digests differ"


def test_offline_open_swe_replay(tmp_path, monkeypatch, offline_sources):
    first = replay(tmp_path / "first", monkeypatch)
    second = replay(tmp_path / "second", monkeypatch)
    assert first == second

    filtered, curated, sidecar, report_bytes = first
    assert curated == (FIXTURE / "curated.jsonl").read_bytes()
    assert filtered == (FIXTURE / "filtered.jsonl").read_bytes()
    assert sidecar == (FIXTURE / "sidecar.jsonl").read_bytes()
    report = json.loads(report_bytes)
    assert report["census"]["total_rows"] == 5
    assert report["census"]["files"][SOURCE_FILE]["by_language_resolved"] == {
        "python|1": 3,
        "python|0": 1,
        "rust|1": 1,
    }
    assert report["filter"] == {
        "total": 5,
        "resolved": 4,
        "excluded_not_resolved": 1,
        "excluded_instance_cap": 0,
        "candidates": 4,
        "distinct_instances": 4,
    }
    assert report["records"] == {"records": 4}
    assert report["curate"] == {
        "filtered_records": 4,
        "curated_records": 3,
        "curated_by_language": {"Python": 2, "Rust": 1},
        "curated_repo_count": 3,
    }
    assert report["verify"]["rust_sample_size"] == 1
    assert report["verify"]["rust_sample"] == [
        {
            "id": "oswe-rs",
            "patch_is_unified_diff": True,
            "reference_patch_present": True,
            "license_nonempty": True,
        }
    ]
    assert report["split"]["swe_bench_repo_overlap"] == ["fixture/lite", "fixture/rs"]
    assert report["split"]["swe_bench_instance_id_overlap"] == [
        "fixture__lite-4",
        "fixture__rs-2",
    ]
    split = report["split"]["repo_split"]
    check_split_digests(split, SPLIT_DIGESTS)
    with pytest.raises(AssertionError, match="Split digests differ"):
        check_split_digests(split, {**SPLIT_DIGESTS, "train": "0" * 64})

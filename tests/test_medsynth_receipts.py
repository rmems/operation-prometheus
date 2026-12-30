import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from lib.hermes_normalize import sha256_bytes  # noqa: E402
from lib.medsynth_receipts import verify_exchange  # noqa: E402

MODEL = "DeepSeek V4.1 Flash"


@pytest.fixture
def exchange(tmp_path):
    def write(*, model=MODEL, row_model=None, rights=True, run_id="offline-run-1"):
        def save(name, value):
            data = (json.dumps(value) + "\n").encode()
            (tmp_path / name).write_bytes(data)
            return sha256_bytes(data)

        identity = {"channel": "hyperagent", "model": model}
        exchange_hashes, manifest_hash = save_returned(save, identity, row_model)
        run = {"captured_at": "2026-12-28T01:02:03Z", "run_id": run_id}
        receipt_hash = save(
            "operator-receipt.json",
            {
                **identity,
                **exchange_hashes,
                **run,
                "manifest_sha256": manifest_hash,
            },
        )
        batch = {
            **identity,
            **exchange_hashes,
            **run,
            "manifest_version": 1,
            "batch_id": "hyperagent-" + exchange_hashes["artifact_sha256"][:20],
            "returned_manifest_sha256": manifest_hash,
            "operator_receipt_sha256": receipt_hash,
            **batch_records(identity, rights),
        }
        save("manifest.json", batch)
        return tmp_path, tmp_path / "manifest.json"

    return write


RECORD = {"id": "offline-task-1", "draft": "synthetic fixture payload"}
PIN_ENTRY = "offline fixture pin"
PIN_HASH = sha256_bytes(PIN_ENTRY.encode())


def save_returned(save, identity, row_model):
    pack_hash = save(
        "task-pack.json",
        {
            **identity,
            "version": 1,
            "pin_entry_sha256": PIN_HASH,
            "tasks": [{"id": RECORD["id"], "format": "mcq"}],
        },
    )
    artifact_hash = save(
        "returned.jsonl",
        {
            **identity,
            "model": row_model or identity["model"],
            "record": RECORD,
        },
    )
    exchange_hashes = {
        "task_pack_sha256": pack_hash,
        "artifact_sha256": artifact_hash,
    }
    manifest_hash = save(
        "returned-manifest.json",
        {
            **identity,
            **exchange_hashes,
            "count": 1,
        },
    )
    return exchange_hashes, manifest_hash


def batch_records(identity, rights):
    content_hash = sha256_bytes(json.dumps(RECORD).encode())
    record = {
        **identity,
        "id": RECORD["id"],
        "lane": "teacher",
        "sha256": content_hash,
        "format": "mcq",
    }
    envelope = {
        "record_id": RECORD["id"],
        "channel": "hyperagent",
        "route": "hyperagent",
        "model_id": identity["model"],
        "teacher_variant": identity["model"],
        "pin_id": "offline-pin",
        "pin_entry": PIN_ENTRY,
        "pin_entry_sha256": PIN_HASH,
        "content_sha256": content_hash,
    }
    return {"records": [record], "rights_envelopes": [envelope] if rights else []}


@pytest.mark.parametrize("run_id", ["offline-run-1", None])
def test_match_is_deterministic_and_held(exchange, run_id):
    paths = exchange(run_id=run_id)
    report = verify_exchange(*paths)
    assert report == verify_exchange(*paths)
    assert report["status"] == "held"
    assert report["reason"] == "no_authorized_engineering_session"
    assert report["run_id"] == run_id
    assert report["model"] == MODEL
    assert len(report["rights_references"]) == 1
    assert "synthetic fixture payload" not in json.dumps(report)
    assert not {"session_id", "trajectory", "serving_vendor"} & report.keys()


@pytest.mark.parametrize(
    ("filename", "reason"),
    [
        ("returned.jsonl", "artifact_sha256_mismatch"),
        ("task-pack.json", "task_pack_sha256_mismatch"),
        ("returned-manifest.json", "returned_manifest_sha256_mismatch"),
        ("operator-receipt.json", "operator_receipt_sha256_mismatch"),
    ],
)
def test_original_byte_mutation_is_refused(exchange, filename, reason):
    directory, manifest = exchange()
    path = directory / filename
    path.write_bytes(path.read_bytes() + b" ")
    assert verify_exchange(directory, manifest) == {
        "status": "refused",
        "reason": reason,
    }


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"model": "Auto"}, "channel_or_model_mismatch"),
        ({"model": "deepseek/deepseek-v4.1-flash-1017"}, "channel_or_model_mismatch"),
        ({"row_model": "Kimi K3"}, "returned_row_identity_mismatch"),
        ({"rights": False}, "missing_rights"),
    ],
)
def test_invalid_metadata_is_refused(exchange, options, reason):
    assert verify_exchange(*exchange(**options)) == {
        "status": "refused",
        "reason": reason,
    }


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("captured_at", "2026-12-28T03:02:01Z", "invalid_capture_time"),
        ("run_id", "other-run", "run_identity_mismatch"),
        ("batch_id", "other-batch", "batch_identity_mismatch"),
    ],
)
def test_batch_identity_mismatch(exchange, field, value, reason):
    directory, manifest = exchange()
    batch = json.loads(manifest.read_bytes())
    batch[field] = value
    manifest.write_text(json.dumps(batch))
    assert verify_exchange(directory, manifest) == {
        "status": "refused",
        "reason": reason,
    }


def test_cli_only_emits_report(exchange):
    directory, manifest = exchange()
    command = [
        sys.executable,
        "scripts/validate_medsynth_receipts.py",
        "--exchange",
        str(directory),
        "--batch-manifest",
        str(manifest),
    ]
    first = subprocess.run(command, check=True, capture_output=True)
    second = subprocess.run(command, check=True, capture_output=True)
    assert first.stdout == second.stdout
    assert json.loads(first.stdout) == verify_exchange(directory, manifest)
    assert sorted(path.name for path in directory.iterdir()) == [
        "manifest.json",
        "operator-receipt.json",
        "returned-manifest.json",
        "returned.jsonl",
        "task-pack.json",
    ]

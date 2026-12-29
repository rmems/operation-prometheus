"""Verify direct Hyperagent lineage using original MedSynth exchange bytes."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from .hermes_normalize import sha256_bytes
from .medsynth_hermes_common import _report_identifier
from .medsynth_receipt_fields import (
    IDENTITY,
    ReceiptError,
    object_from,
    require,
    same_identity,
)
from .medsynth_receipt_rows import verify_rows

MODELS = (
    "DeepSeek V4.1 Flash 1214",
    "DeepSeek V4.1 Flash",
    "DeepSeek V4 Pro",
    "DeepSeek V4 Flash",
    "Kimi K3.1 Pro",
    "Kimi K3",
    "Kimi K2.6",
    "Mistral Large 4",
)
FILES = (
    "task-pack.json",
    "returned.jsonl",
    "returned-manifest.json",
    "operator-receipt.json",
)
MAX_BYTES = 1024 * 1024
CAPTURE_TIME = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})",
    re.ASCII,
)


def read_evidence(path: Path) -> bytes:
    with path.open("rb") as stream:
        payload = stream.read(MAX_BYTES + 1)
    require(len(payload) <= MAX_BYTES, "evidence_too_large")
    return payload


def verify_exchange(exchange: Path, batch_manifest: Path) -> dict:
    """Return a deterministic held receipt or a refusal without input content."""
    try:
        return _verify_exchange(exchange, batch_manifest)
    except ReceiptError as exc:
        reason = str(exc)
    except OSError:
        reason = "unreadable_evidence"
    except (ValueError, RecursionError):
        reason = "invalid_evidence"
    return {"status": "refused", "reason": reason}


def _verify_exchange(exchange, batch_manifest):
    payloads = {filename: read_evidence(exchange / filename) for filename in FILES}
    artifact = payloads["returned.jsonl"]
    batch_bytes = read_evidence(batch_manifest)
    pack, returned, receipt, batch = map(
        object_from,
        (
            payloads["task-pack.json"],
            payloads["returned-manifest.json"],
            payloads["operator-receipt.json"],
            batch_bytes,
        ),
    )
    model = verify_manifest_identity(pack, returned, receipt, batch)
    digests = verify_hashes(payloads, returned, receipt, batch)
    batch_id = "hyperagent-" + digests["artifact_sha256"][:20]
    require(batch.get("batch_id") == batch_id, "batch_identity_mismatch")
    run = verify_run(receipt, batch)
    rights = verify_rows(artifact, pack, returned.get("count"), batch)
    return {
        "status": "held",
        "reason": "no_authorized_engineering_session",
        "channel": "hyperagent",
        "model": model,
        "batch_id": batch_id,
        **run,
        **digests,
        "batch_manifest_sha256": sha256_bytes(batch_bytes),
        "rights_references": rights,
    }


def is_v1(version):
    return type(version) is int and version == 1


def verify_manifest_identity(pack, returned, receipt, batch):
    model = receipt.get("model")
    require(
        model in MODELS
        and all(
            same_identity(value, model) for value in (pack, returned, receipt, batch)
        ),
        "channel_or_model_mismatch",
    )
    require(
        is_v1(pack.get("version")) and is_v1(batch.get("manifest_version")),
        "unsupported_manifest_version",
    )
    return model


def verify_hashes(payloads, returned, receipt, batch):
    digests = {
        "task_pack_sha256": sha256_bytes(payloads["task-pack.json"]),
        "artifact_sha256": sha256_bytes(payloads["returned.jsonl"]),
    }
    for field, digest in digests.items():
        require(
            digest == receipt.get(field) == returned.get(field) == batch.get(field),
            field + "_mismatch",
        )
    returned_digest = sha256_bytes(payloads["returned-manifest.json"])
    receipt_digest = sha256_bytes(payloads["operator-receipt.json"])
    require(
        returned_digest
        == receipt.get("manifest_sha256")
        == batch.get("returned_manifest_sha256"),
        "returned_manifest_sha256_mismatch",
    )
    require(
        receipt_digest == batch.get("operator_receipt_sha256"),
        "operator_receipt_sha256_mismatch",
    )
    return {
        **digests,
        "returned_manifest_sha256": returned_digest,
        "operator_receipt_sha256": receipt_digest,
    }


def verify_run(receipt, batch):
    captured_at = receipt.get("captured_at")
    require(
        captured_at == batch.get("captured_at") and valid_capture_time(captured_at),
        "invalid_capture_time",
    )
    run_id = receipt.get("run_id")
    require("run_id" in batch and run_id == batch["run_id"], "run_identity_mismatch")
    require(run_id is None or valid_run_id(run_id), "run_identity_mismatch")
    return {"captured_at": captured_at, "run_id": run_id}


def valid_run_id(run_id):
    return (
        isinstance(run_id, str)
        and IDENTITY.fullmatch(run_id) is not None
        and _report_identifier(run_id) == run_id
    )


def valid_capture_time(captured_at):
    if not isinstance(captured_at, str) or not CAPTURE_TIME.fullmatch(captured_at):
        return False
    try:
        datetime.fromisoformat(captured_at.upper().replace("Z", "+00:00"))
    except ValueError:
        return False
    return True

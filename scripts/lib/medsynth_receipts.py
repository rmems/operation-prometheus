"""Verify direct Hyperagent lineage using original MedSynth exchange bytes."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from .hermes_json import _iter_jsonl_lines, _parse_json_object
from .hermes_normalize import sha256_bytes
from .medsynth_hermes_common import (
    _canonical_sha256,
    _pin_entry_sha256,
    _report_identifier,
)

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
IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}")


class ReceiptError(ValueError):
    """Refusal with a fixed reason code, safe to report."""


def require(condition, code):
    if not condition:
        raise ReceiptError(code)


def read_evidence(path: Path) -> bytes:
    with path.open("rb") as stream:
        payload = stream.read(MAX_BYTES + 1)
    require(len(payload) <= MAX_BYTES, "evidence_too_large")
    return payload


def object_from(payload):
    value, _ = _parse_json_object(payload)
    require(value is not None, "invalid_json_object")
    return value


def same_identity(value, model):
    return value.get("channel") == "hyperagent" and value.get("model") == model


def indexed(items, key):
    require(isinstance(items, list) and 1 <= len(items) <= 6, "invalid_record_coverage")
    result = {}
    for item in items:
        identifier = item.get(key) if isinstance(item, dict) else None
        require(
            isinstance(identifier, str) and bool(IDENTITY.fullmatch(identifier)),
            "invalid_record_identity",
        )
        require(identifier not in result, "duplicate_record_identity")
        result[identifier] = item
    return result


def raw_record_hash(line):
    # The MedSynth content digest covers the raw record JSON value, excluding
    # the outer wrapper and whitespace around the value.
    decoder = json.JSONDecoder()
    rest = line.decode("utf-8").lstrip()[1:].lstrip()
    for _ in range(3):
        key, end = decoder.raw_decode(rest)
        rest = rest[end:].lstrip()[1:].lstrip()
        _, end = decoder.raw_decode(rest)
        if key == "record":
            return sha256_bytes(rest[:end].encode("utf-8"))
        rest = rest[end:].lstrip()[1:].lstrip()
    raise ReceiptError("invalid_returned_row")


def verify_rows(artifact, pack, returned, batch, model):
    tasks = indexed(pack.get("tasks"), "id")
    records = indexed(batch.get("records"), "id")
    require(bool(batch.get("rights_envelopes")), "missing_rights")
    rights = indexed(batch["rights_envelopes"], "record_id")
    lines = _iter_jsonl_lines(artifact)
    count = returned.get("count")
    require(
        type(count) is int
        and count == len(lines) == len(tasks)
        and tasks.keys() == records.keys() == rights.keys(),
        "invalid_record_coverage",
    )
    verified = []
    seen = set()
    for _, line in lines:
        row = object_from(line)
        require(
            set(row) == {"channel", "model", "record"} and same_identity(row, model),
            "returned_row_identity_mismatch",
        )
        record = row["record"]
        identifier = record.get("id") if isinstance(record, dict) else None
        require(
            isinstance(identifier, str)
            and identifier in tasks
            and identifier not in seen,
            "invalid_record_coverage",
        )
        seen.add(identifier)
        digest = raw_record_hash(line)
        metadata, envelope = records[identifier], rights[identifier]
        require(
            same_identity(metadata, model)
            and metadata.get("sha256") == digest
            and metadata.get("lane") == "teacher"
            and metadata.get("format") == tasks[identifier].get("format"),
            "batch_record_mismatch",
        )
        verified.append(verify_rights(envelope, pack, model, digest))
    return verified


def verify_rights(envelope, pack, model, digest):
    require(
        all(
            field not in envelope
            for field in (
                "session_file",
                "session_sha256",
                "serving_vendor",
                "served_model",
            )
        ),
        "unexpected_session_or_provider",
    )
    require(
        envelope.get("channel") == envelope.get("route") == "hyperagent"
        and envelope.get("model_id") == envelope.get("teacher_variant") == model
        and envelope.get("content_sha256") == digest,
        "rights_binding_mismatch",
    )
    pin_id, pin_entry = envelope.get("pin_id"), envelope.get("pin_entry")
    require(
        isinstance(pin_id, str)
        and bool(IDENTITY.fullmatch(pin_id))
        and _report_identifier(pin_id) == pin_id
        and isinstance(pin_entry, str)
        and bool(pin_entry.strip()),
        "missing_rights",
    )
    pin_hash = _pin_entry_sha256(pin_entry)
    require(
        pin_hash == envelope.get("pin_entry_sha256") == pack.get("pin_entry_sha256"),
        "rights_pin_mismatch",
    )
    return {
        "pin_id": pin_id,
        "pin_entry_sha256": pin_hash,
        "rights_envelope_sha256": _canonical_sha256(envelope),
        "content_sha256": digest,
    }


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
    pack_bytes, artifact, returned_bytes, receipt_bytes = (
        read_evidence(exchange / filename) for filename in FILES
    )
    batch_bytes = read_evidence(batch_manifest)
    pack, returned, receipt, batch = map(
        object_from, (pack_bytes, returned_bytes, receipt_bytes, batch_bytes)
    )
    model = receipt.get("model")
    require(
        model in MODELS
        and all(
            same_identity(value, model) for value in (pack, returned, receipt, batch)
        ),
        "channel_or_model_mismatch",
    )
    require(
        type(pack.get("version")) is int
        and pack["version"] == 1
        and type(batch.get("manifest_version")) is int
        and batch["manifest_version"] == 1,
        "unsupported_manifest_version",
    )
    digests = {
        "task_pack_sha256": sha256_bytes(pack_bytes),
        "artifact_sha256": sha256_bytes(artifact),
    }
    for field, digest in digests.items():
        require(
            digest == receipt.get(field) == returned.get(field) == batch.get(field),
            field + "_mismatch",
        )
    returned_digest = sha256_bytes(returned_bytes)
    receipt_digest = sha256_bytes(receipt_bytes)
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
    batch_id = "hyperagent-" + digests["artifact_sha256"][:20]
    require(batch.get("batch_id") == batch_id, "batch_identity_mismatch")
    captured_at, run_id = receipt.get("captured_at"), receipt.get("run_id")
    require(
        isinstance(captured_at, str)
        and bool(CAPTURE_TIME.fullmatch(captured_at))
        and captured_at == batch.get("captured_at"),
        "invalid_capture_time",
    )
    try:
        datetime.fromisoformat(captured_at.upper().replace("Z", "+00:00"))
    except ValueError:
        raise ReceiptError("invalid_capture_time") from None
    require(
        "run_id" in batch
        and run_id == batch["run_id"]
        and (
            run_id is None
            or (
                isinstance(run_id, str)
                and IDENTITY.fullmatch(run_id)
                and _report_identifier(run_id) == run_id
            )
        ),
        "run_identity_mismatch",
    )
    rights = verify_rows(artifact, pack, returned, batch, model)
    return {
        "status": "held",
        "reason": "no_authorized_engineering_session",
        "channel": "hyperagent",
        "model": model,
        "batch_id": batch_id,
        "run_id": run_id,
        "captured_at": captured_at,
        **digests,
        "batch_manifest_sha256": sha256_bytes(batch_bytes),
        "returned_manifest_sha256": returned_digest,
        "operator_receipt_sha256": receipt_digest,
        "rights_references": rights,
    }

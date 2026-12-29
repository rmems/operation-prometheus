"""Verify batch-record coverage and rights against the returned exchange."""

import json

from .hermes_json import _iter_jsonl_lines
from .hermes_normalize import sha256_bytes
from .medsynth_hermes_common import (
    _canonical_sha256,
    _pin_entry_sha256,
    _report_identifier,
)
from .medsynth_receipt_fields import (
    IDENTITY,
    ReceiptError,
    object_from,
    require,
    same_identity,
)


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


def verify_rows(artifact, pack, count, batch):
    tasks, records, rights = covered_records(pack, batch)
    lines = _iter_jsonl_lines(artifact)
    require(
        type(count) is int and count == len(lines) == len(tasks),
        "invalid_record_coverage",
    )
    verified = []
    for _, line in lines:
        identifier = returned_record_id(line, pack["model"])
        require(identifier in tasks, "invalid_record_coverage")
        task = tasks.pop(identifier)
        digest = raw_record_hash(line)
        verify_record(records[identifier], task, digest, pack["model"])
        verified.append(verify_rights(rights[identifier], pack, digest))
    return verified


def covered_records(pack, batch):
    tasks = indexed(pack.get("tasks"), "id")
    records = indexed(batch.get("records"), "id")
    require(bool(batch.get("rights_envelopes")), "missing_rights")
    rights = indexed(batch["rights_envelopes"], "record_id")
    require(tasks.keys() == records.keys() == rights.keys(), "invalid_record_coverage")
    return tasks, records, rights


def returned_record_id(line, model):
    row = object_from(line)
    require(
        set(row) == {"channel", "model", "record"} and same_identity(row, model),
        "returned_row_identity_mismatch",
    )
    record = row["record"]
    identifier = record.get("id") if isinstance(record, dict) else None
    require(isinstance(identifier, str), "invalid_record_coverage")
    return identifier


def verify_record(metadata, task, digest, model):
    require(
        all(
            (
                same_identity(metadata, model),
                metadata.get("sha256") == digest,
                metadata.get("lane") == "teacher",
                metadata.get("format") == task.get("format"),
            )
        ),
        "batch_record_mismatch",
    )


def verify_rights(envelope, pack, digest):
    model = pack["model"]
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

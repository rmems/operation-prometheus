"""Validate and convert rights envelopes from a medsynth batch."""

from __future__ import annotations

from typing import Any

from .medsynth_hermes_common import (
    _BatchContext,
    _canonical_sha256,
    _has_lone_surrogate,
    _optional_str,
    _refusal,
    _unique_reasons,
)
from .medsynth_hermes_session import _convert_bound_session
from .medsynth_hermes_validate import (
    _cross_bind_errors,
    _envelope_errors,
    _safe_session_file,
    _session_binding,
)


def _convert_envelope_list(
    manifest: dict[str, Any], context: _BatchContext
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], set[str]]:
    artifacts: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    referenced_files: set[str] = set()
    envelopes = manifest.get("rights_envelopes")
    if not isinstance(envelopes, list):
        return artifacts, decisions, referenced_files
    for envelope in envelopes:
        artifact, decision = _convert_envelope(
            envelope,
            context=context,
            referenced_files=referenced_files,
        )
        decisions.append(decision)
        if artifact is not None:
            artifacts.append(artifact)
    return artifacts, decisions, referenced_files

def _convert_envelope(
    envelope: Any,
    *,
    context: _BatchContext,
    referenced_files: set[str],
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    if not isinstance(envelope, dict):
        return None, _refusal(reasons=[*context.base_reasons, "invalid_rights_envelope"])
    if _has_lone_surrogate(envelope):
        return None, _refusal(reasons=[*context.base_reasons, "invalid_rights_envelope"])
    decision_base = _envelope_decision_base(envelope, context)
    binding = _session_binding(envelope)
    session_file = decision_base["session_file"]
    if session_file is not None and _safe_session_file(session_file):
        referenced_files.add(session_file)
    reasons = [
        *context.base_reasons,
        *_envelope_errors(envelope),
        *_cross_bind_errors(envelope, context.manifest),
    ]
    if reasons:
        return None, _refusal(reasons=_unique_reasons(reasons), **decision_base)
    assert binding is not None
    return _convert_bound_session(
        binding,
        envelope=envelope,
        context=context,
        decision_base=decision_base,
    )

def _envelope_decision_base(
    envelope: dict[str, Any], context: _BatchContext
) -> dict[str, Any]:
    return {
        "batch_id": context.batch_id or None,
        "record_id": _optional_str(envelope.get("record_id")),
        "rights_envelope_sha256": _canonical_sha256(envelope),
        "session_file": _optional_str(envelope.get("session_file")),
        "session_id": None,
        "session_sha256": _optional_str(envelope.get("session_sha256")),
        "trajectory_id": None,
    }

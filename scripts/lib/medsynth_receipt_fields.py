"""Shared fields and refusals for recorded MedSynth receipts."""

import re

from .hermes_json import _parse_json_object

IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}")


class ReceiptError(ValueError):
    """Refusal with a fixed reason code, safe to report."""


def require(condition, code):
    if not condition:
        raise ReceiptError(code)


def object_from(payload):
    value, _ = _parse_json_object(payload)
    require(value is not None, "invalid_json_object")
    return value


def same_identity(value, model):
    return value.get("channel") == "hyperagent" and value.get("model") == model

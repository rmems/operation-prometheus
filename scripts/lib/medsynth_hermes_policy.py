"""Shared policy for medsynth Hermes artifact production and validation."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlsplit

from .ci_private_refs import private_reference_errors
from .hermes_sanitize import SECRET_QUERY_KEYS, UnsafeUrlError, sanitize_url


def is_hermes_route(value: object) -> bool:
    return value in ("Hermes via Merge Gateway", "Hermes via OpenRouter")


def rights_url_errors(rights: dict) -> list[str]:
    return [
        error
        for field in ("terms_url", "route_terms_url")
        if isinstance((url := rights.get(field)), str)
        for error in _rights_url_errors(url)
    ]


def _rights_url_errors(url: str) -> list[str]:
    errors = private_reference_errors(url)
    if errors:
        return errors
    try:
        sanitize_url(url)
    except UnsafeUrlError:
        return ["unsafe rights terms URL"]
    query = urlsplit(url).query
    if any(key.casefold() in SECRET_QUERY_KEYS for key, _ in parse_qsl(query)):
        return ["credential query in rights terms URL"]
    return []


def trace_event_kind_errors(events: list[Any]) -> list[str]:
    ordered = [(index, event) for index, event in enumerate(events) if isinstance(event, dict)]
    final_assistant = max(
        (index for index, event in ordered if event.get("role") == "assistant"),
        default=-1,
    )
    mismatched = any(
        event.get("kind") != event_kind(str(event.get("role")), index, final_assistant)
        for index, event in ordered
    )
    return ["trace event kind does not match role and position"] if mismatched else []


def event_kind(role: str, index: int, final_assistant: int) -> str:
    if role in {"system", "user"}:
        return "prompt"
    if role == "tool":
        return "tool_event"
    if role == "assistant":
        return "output" if index == final_assistant else "decision"
    return "other"

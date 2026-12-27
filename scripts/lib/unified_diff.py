"""Check textual unified-diff hunks without applying the patch."""

import re
from collections.abc import Iterator

_FILE_HEADERS = re.compile(
    r"^--- [^\S\n]*[^\s][^\n]*\n"
    r"\+\+\+ [^\S\n]*[^\s][^\n]*\n"
    r"(?=@@ )",
    re.MULTILINE,
)
_HUNK_HEADER = re.compile(r"@@ -[0-9]+(?:,([0-9]+))? \+[0-9]+(?:,([0-9]+))? @@.*")


def _hunk_has_declared_lines(lines: Iterator[str], old: str, new: str) -> bool:
    old_count = int(old or "1")
    new_count = int(new or "1")
    changed = False
    for line in lines:
        if line == r"\ No newline at end of file":
            continue
        prefix = line[:1]
        if prefix not in (" ", "-", "+"):
            return False
        changed |= prefix != " "
        old_count -= prefix != "+"
        new_count -= prefix != "-"
        if min(old_count, new_count) < 0:
            return False
        if old_count == new_count == 0:
            return changed
    return False


def has_unified_diff(patch: object) -> bool:
    """Accept file headers followed by complete textual hunks with changes."""
    if not isinstance(patch, str):
        return False
    normalized = patch.replace("\r\n", "\n")
    if not _FILE_HEADERS.search(normalized):
        return False
    lines = iter(normalized.split("\n"))
    for line in lines:
        if not line.startswith("@@ "):
            continue
        header = _HUNK_HEADER.fullmatch(line)
        if header is None or not _hunk_has_declared_lines(lines, *header.groups()):
            return False
    return True

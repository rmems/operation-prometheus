"""Check textual unified-diff hunks without applying the patch."""

import re

_FILE_HEADERS = re.compile(
    r"^(?:diff --git [^\n]+\n"
    r"(?:(?:index|old mode|new mode|new file mode|deleted file mode|"
    r"similarity index|dissimilarity index|rename from|rename to|copy from|copy to)"
    r" [^\n]+\n)*)?"
    r"--- [^\S\n]*[^\s][^\n]*\n"
    r"\+\+\+ [^\S\n]*[^\s][^\n]*\n",
    re.MULTILINE,
)
_HUNK_HEADER = re.compile(r"@@ -([0-9]+)(?:,([0-9]+))? \+([0-9]+)(?:,([0-9]+))? @@[^\n]*\n")
_LINE = re.compile(r"[^\n]*\n")
_NO_NEWLINE = "\\ No newline at end of file\n"
_LINE_COUNTS = {" ": (1, 1), "-": (1, 0), "+": (0, 1)}


def _consume_hunk(patch: str, offset: int, old: int, new: int) -> int | None:
    changed = False
    for match in _LINE.finditer(patch, offset):
        line = match[0]
        if line == _NO_NEWLINE:
            continue
        counts = _LINE_COUNTS.get(line[0])
        if counts is None:
            return None
        old_lines, new_lines = counts
        changed |= old_lines != new_lines
        old -= old_lines
        new -= new_lines
        if min(old, new) < 0:
            return None
        if old == new == 0:
            return match.end() if changed else None
    return None


def _hunk_ranges(header: re.Match[str]) -> tuple[int, int, int, int]:
    old_start, old_count, new_start, new_count = header.groups()
    return int(old_start), int(old_count or "1"), int(new_start), int(new_count or "1")


def _consume_file(patch: str, offset: int) -> int | None:
    old_next = new_next = 0
    header = _HUNK_HEADER.match(patch, offset)
    if header is None:
        return None
    while header is not None:
        old_start, old_count, new_start, new_count = _hunk_ranges(header)
        if old_start < old_next or new_start < new_next:
            return None
        end = _consume_hunk(patch, header.end(), old_count, new_count)
        if end is None:
            return None
        offset = end + len(_NO_NEWLINE) if patch.startswith(_NO_NEWLINE, end) else end
        old_next = old_start + old_count
        new_next = new_start + new_count
        header = _HUNK_HEADER.match(patch, offset)
    return offset


def has_unified_diff(patch: object) -> bool:
    """Accept complete textual file diffs without applying them."""
    if not isinstance(patch, str):
        return False
    normalized = patch.replace("\r\n", "\n")
    first = _FILE_HEADERS.search(normalized)
    if first is None:
        return False
    try:
        return _consume_files(normalized, first.start())
    except ValueError:
        # A malformed decimal field can exceed Python's integer parsing limit.
        return False


def _consume_files(patch: str, offset: int) -> bool:
    while offset < len(patch):
        header = _FILE_HEADERS.match(patch, offset)
        if header is None:
            return False
        end = _consume_file(patch, header.end())
        if end is None:
            return False
        offset = end
    return True

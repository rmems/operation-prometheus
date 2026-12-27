"""Check textual unified-diff hunks without applying the patch."""

import re

_FILE_HEADERS = re.compile(
    r"^(?:diff --git [^\n]+\n"
    r"(?P<metadata>(?:(?:index|old mode|new mode|new file mode|deleted file mode|"
    r"similarity index|dissimilarity index|rename from|rename to|copy from|copy to)"
    r" [^\n]+\n)*))?"
    r"--- (?P<old>[^\S\n]*[^\s][^\n]*)\n"
    r"\+\+\+ (?P<new>[^\S\n]*[^\s][^\n]*)\n",
    re.MULTILINE,
)
_HUNK_HEADER = re.compile(r"@@ -([0-9]+)(?:,([0-9]+))? \+([0-9]+)(?:,([0-9]+))? @@[^\n]*\n")
_BODY_LINE = re.compile(r"([ +\-])[^\n]*\n(?:\\ No newline at end of file\n)?")
_LINE_COUNTS = {" ": (1, 1), "-": (1, 0), "+": (0, 1)}
_AMBIGUOUS_PLAIN_BOUNDARY = re.compile(r"^--- [^\n]+\n\+\+\+ [^\n]+\n(?=@@ )", re.MULTILINE)
_METADATA_ONLY = re.compile(
    r"diff --git [^\n]+\n"
    r"(?:old mode [0-7]{6}\nnew mode [0-7]{6}\n"
    r"|similarity index 100%\nrename from [^\n]+\nrename to [^\n]+\n"
    r"|similarity index 100%\ncopy from [^\n]+\ncopy to [^\n]+\n)"
    r"(?=diff --git |\Z)"
)


def _consume_hunk(patch: str, offset: int, old: int, new: int) -> int | None:
    changed = False
    while max(old, new) > 0:
        match = _BODY_LINE.match(patch, offset)
        if match is None:
            return None
        old_lines, new_lines = _LINE_COUNTS[match[1]]
        changed |= old_lines != new_lines
        old -= old_lines
        new -= new_lines
        if min(old, new) < 0:
            return None
        offset = match.end()
    return offset if changed else None


def _hunk_ranges(header: re.Match[str]) -> tuple[int, int, int, int]:
    old_start, old_count, new_start, new_count = header.groups()
    return int(old_start), int(old_count or "1"), int(new_start), int(new_count or "1")


def _consume_file(patch: str, offset: int, *, git_file: bool) -> int | None:
    old_next = new_next = 0
    header = _HUNK_HEADER.match(patch, offset)
    if header is None:
        return None
    while header is not None:
        old_start, old_count, new_start, new_count = _hunk_ranges(header)
        if old_start < old_next or new_start < new_next:
            return None
        end = _consume_file_hunk(patch, header.end(), (old_count, new_count), git_file)
        if end is None:
            return None
        offset = end
        old_next = old_start + old_count
        new_next = new_start + new_count
        header = _HUNK_HEADER.match(patch, offset)
    return offset


def _consume_file_hunk(patch: str, start: int, counts: tuple[int, int], git_file: bool) -> int | None:
    end = _consume_hunk(patch, start, *counts)
    if end is None or git_file:
        return end
    # Plain header-like changes followed by a new hunk may instead be the
    # next file header. Require an explicit Git boundary for that case.
    if _AMBIGUOUS_PLAIN_BOUNDARY.search(patch, start, end + 3):
        return None
    return end


def _normalize_patch(patch: str) -> str:
    # Open-SWE may omit the final LF at the JSON string boundary.
    return patch.replace("\r\n", "\n").removesuffix("\n") + "\n"


def has_unified_diff(patch: object) -> bool:
    """Accept complete textual file diffs without applying them."""
    if not isinstance(patch, str):
        return False
    try:
        return _consume_files(_normalize_patch(patch))
    except ValueError:
        # A malformed decimal field can exceed Python's integer parsing limit.
        return False


def _mode_matches_path(metadata: str, mode: str, path: str) -> bool:
    return (
        not re.search(rf"^{mode} ", metadata, re.MULTILINE)
        or path.partition("\t")[0].strip() == "/dev/null"
    )


def _has_consistent_mode(header: re.Match[str]) -> bool:
    metadata = header["metadata"] or ""
    return _mode_matches_path(metadata, "new file mode", header["old"]) and _mode_matches_path(
        metadata, "deleted file mode", header["new"]
    )


def _consume_files(patch: str) -> bool:
    offset = 0
    found_text = False
    while offset < len(patch):
        metadata_only = _METADATA_ONLY.match(patch, offset)
        if metadata_only is not None:
            offset = metadata_only.end()
            continue
        header = _FILE_HEADERS.match(patch, offset)
        if header is None or not _has_consistent_mode(header):
            return False
        end = _consume_file(patch, header.end(), git_file=patch.startswith("diff --git ", offset))
        if end is None:
            return False
        found_text = True
        offset = end
    return found_text

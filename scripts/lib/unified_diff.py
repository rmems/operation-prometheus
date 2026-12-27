"""Check textual unified-diff hunks without applying the patch."""

import re
from collections.abc import Iterator

_FILE_HEADERS = re.compile(
    r"^(?:diff --git [^\n]+\n"
    r"(?:(?:index|old mode|new mode|new file mode|deleted file mode|"
    r"similarity index|dissimilarity index|rename from|rename to|copy from|copy to)"
    r" [^\n]+\n)*)?"
    r"--- [^\S\n]*[^\s][^\n]*\n"
    r"\+\+\+ [^\S\n]*[^\s][^\n]*\n",
    re.MULTILINE,
)
_HUNK_HEADER = re.compile(r"@@ -[0-9]+(?:,([0-9]+))? \+[0-9]+(?:,([0-9]+))? @@.*")


def _hunk_has_declared_lines(lines: Iterator[str], old: str, new: str) -> bool:
    try:
        old_count = int(old or "1")
        new_count = int(new or "1")
    except ValueError:
        return False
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


def _section_has_complete_hunks(section: str) -> bool:
    if not section.startswith("@@ "):
        return False
    lines = iter(section.split("\n"))
    for line in lines:
        if line in ("", r"\ No newline at end of file"):
            continue
        header = _HUNK_HEADER.fullmatch(line)
        if header is None or not _hunk_has_declared_lines(lines, *header.groups()):
            return False
    return True


def has_unified_diff(patch: object) -> bool:
    """Accept file headers followed by complete textual hunks with changes."""
    if not isinstance(patch, str):
        return False
    preamble, *sections = _FILE_HEADERS.split(patch.replace("\r\n", "\n"))
    if re.search(r"^(?:diff --git|--- |\+\+\+ )", preamble, re.MULTILINE):
        return False
    return bool(sections) and all(map(_section_has_complete_hunks, sections))

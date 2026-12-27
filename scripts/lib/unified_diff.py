"""Check textual unified-diff hunks without applying the patch."""

import hashlib
import re

_QUOTED_PATH = r'"(?:[^"\\\n]|\\[^\n])+"'
_UNQUOTED_PATH = r'[^"\s][^\n]*'
_GIT_PATH = rf"(?:{_QUOTED_PATH}|{_UNQUOTED_PATH})"
_GIT_HEADER = rf"diff --git (?P<git_paths>{_GIT_PATH} {_GIT_PATH})\n"
_INDEX = r"index [0-9a-f]{4,64}\.\.[0-9a-f]{4,64}(?: [0-7]{6})?\n"
_MODE_PAIR = r"old mode [0-7]{6}\nnew mode [0-7]{6}\n"
_FILE_HEADERS = re.compile(
    rf"^(?:{_GIT_HEADER}"
    r"(?P<metadata>(?:(?:old mode|new mode|new file mode|deleted file mode) [0-7]{6}\n|"
    rf"{_INDEX}|"
    r"(?:similarity index|dissimilarity index|rename from|rename to|copy from|copy to)"
    r" [^\n]+\n)*))?"
    r"--- (?P<old>[^\S\n]*[^\s][^\n]*)\n"
    r"\+\+\+ (?P<new>[^\S\n]*[^\s][^\n]*)\n",
    re.MULTILINE,
)
_HUNK_HEADER = re.compile(
    r"@@ -([0-9]+)(?:,([0-9]+))? \+([0-9]+)(?:,([0-9]+))? @@[^\n]*\n"
)
_BODY_LINE = re.compile(r"([ +\-])[^\n]*\n(\\ No newline at end of file\n)?")
_LINE_COUNTS = {" ": (1, 1), "-": (1, 0), "+": (0, 1)}
_AMBIGUOUS_PLAIN_BOUNDARY = re.compile(
    r"^--- [^\n]+\n\+\+\+ [^\n]+\n(?=@@ )", re.MULTILINE
)
_BASE85 = r"[0-9A-Za-z!#$%&()*+;<=>?@^_`{|}~\-]"
_BINARY_ROW = re.compile(rf"([A-Za-z])({_BASE85}+)\n")
_BINARY_BLOCK = rf"(?:literal|delta) [0-9]+\n(?:[A-Za-z]{_BASE85}+\n)+\n"
_METADATA_ONLY = re.compile(
    _GIT_HEADER + rf"(?:{_MODE_PAIR}"
    rf"|(?:{_MODE_PAIR})?similarity index 100%\nrename from [^\n]+\nrename to [^\n]+\n"
    rf"|(?:{_MODE_PAIR})?similarity index 100%\ncopy from [^\n]+\ncopy to [^\n]+\n"
    rf"|(?:(?P<binary_mode>new file mode|deleted file mode) [0-7]{{6}}\n|{_MODE_PAIR})?"
    rf"(?:{_INDEX})?Binary files (?P<binary_paths>[^\n]+) differ\n"
    rf"|(?:(?:new file mode|deleted file mode) [0-7]{{6}}\n|{_MODE_PAIR})?"
    rf"{_INDEX}GIT binary patch\n(?P<binary_payload>(?:{_BINARY_BLOCK}){{1,2}})"
    r"|new file mode [0-7]{6}\nindex 0{4,64}\.\.(?P<new_empty>[0-9a-f]{4,64})\n"
    r"|deleted file mode [0-7]{6}\nindex (?P<old_empty>[0-9a-f]{4,64})\.\.0{4,64}\n)"
    r"(?=diff --git |\Z)"
)

_EMPTY_BLOB_IDS = (
    hashlib.sha1(b"blob 0\0", usedforsecurity=False).hexdigest(),
    hashlib.sha256(b"blob 0\0").hexdigest(),
)
_RangeBoundary = tuple[int, bool]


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
        if not _valid_remaining_counts(match[2], (old_lines, new_lines), (old, new)):
            return None
        offset = match.end()
    return offset if changed else None


def _valid_remaining_counts(
    marker: str | None, consumed: tuple[int, int], remaining: tuple[int, int]
) -> bool:
    if marker:
        return all(count == 0 for used, count in zip(consumed, remaining) if used)
    return min(remaining) >= 0


def _hunk_range(start: str, size: str | None) -> tuple[int, int]:
    count = int(size or "1")
    return int(start) - bool(count), count


def _hunk_ranges(header: re.Match[str]) -> tuple[tuple[int, int], tuple[int, int]]:
    old_start, old_count, new_start, new_count = header.groups()
    return _hunk_range(old_start, old_count), _hunk_range(new_start, new_count)


def _range_follows(start: int, count: int, boundary: _RangeBoundary) -> bool:
    minimum, closed = boundary
    return start == minimum and count == 0 if closed else start >= minimum


def _ranges_follow(
    old: tuple[int, int],
    new: tuple[int, int],
    old_end: _RangeBoundary,
    new_end: _RangeBoundary,
) -> bool:
    return (
        old[0] - old_end[0] == new[0] - new_end[0]
        and _range_follows(*old, old_end)
        and _range_follows(*new, new_end)
    )


def _next_line(
    start: int, count: int, boundary: _RangeBoundary, terminated: bool
) -> _RangeBoundary:
    return start + count, boundary[1] or terminated


def _is_absent(path: str) -> bool:
    return path.partition("\t")[0].strip() == "/dev/null"


def _initial_line(path: str) -> _RangeBoundary:
    return 0, _is_absent(path)


def _consume_file(patch: str, header: re.Match[str]) -> int | None:
    offset = header.end()
    old_next, new_next = _initial_line(header["old"]), _initial_line(header["new"])
    git_file = patch.startswith("diff --git ", header.start())
    hunk = _HUNK_HEADER.match(patch, offset)
    if hunk is None:
        return None
    while hunk is not None:
        old_range, new_range = _hunk_ranges(hunk)
        if not _ranges_follow(old_range, new_range, old_next, new_next):
            return None
        end = _consume_file_hunk(
            patch, hunk.end(), (old_range[1], new_range[1]), git_file
        )
        if end is None:
            return None
        old_eof, new_eof = _marked_sides(patch, hunk.end(), end)
        old_next = _next_line(*old_range, old_next, old_eof)
        new_next = _next_line(*new_range, new_next, new_eof)
        offset = end
        hunk = _HUNK_HEADER.match(patch, offset)
    return offset


def _marked_sides(patch: str, start: int, end: int) -> tuple[bool, bool]:
    prefixes = {line[1] for line in _BODY_LINE.finditer(patch, start, end) if line[2]}
    return bool(prefixes & {" ", "-"}), bool(prefixes & {" ", "+"})


def _consume_file_hunk(
    patch: str, start: int, counts: tuple[int, int], git_file: bool
) -> int | None:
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
    return not re.search(rf"^{mode} ", metadata, re.MULTILINE) or _is_absent(path)


def _has_consistent_mode(header: re.Match[str]) -> bool:
    metadata = header["metadata"] or ""
    return all(
        (
            _mode_matches_path(metadata, "new file mode", header["old"]),
            _mode_matches_path(metadata, "deleted file mode", header["new"]),
            not (_is_absent(header["old"]) and _is_absent(header["new"])),
        )
    )


def _matches_metadata_path(path: str, declared: str) -> bool:
    filename = path.partition("\t")[0].strip('"')
    declared = declared.strip('"')
    return filename == declared or filename.endswith("/" + declared)


def _has_consistent_move(header: re.Match[str]) -> bool:
    for match in re.finditer(
        r"^(?:rename|copy) (from|to) ([^\n]+)", header["metadata"] or "", re.MULTILINE
    ):
        side = "old" if match[1] == "from" else "new"
        if not _matches_metadata_path(header[side], match[2]):
            return False
    return True


def _valid_file_header(header: re.Match[str]) -> bool:
    return _has_consistent_mode(header) and _has_consistent_move(header)


def _path_pairs(paths: str, delimiter: str = " "):
    for separator in re.finditer(delimiter, paths):
        old, new = paths[: separator.start()], paths[separator.end() :]
        if re.fullmatch(_GIT_PATH, old) and re.fullmatch(_GIT_PATH, new):
            yield old.strip('"'), new.strip('"')


def _same_file_paths(old: str, new: str) -> bool:
    # Custom Git prefixes can be empty or contain multiple components.
    return (
        old == new
        or old.endswith("/" + new)
        or new.endswith("/" + old)
        or (
            "/" in old and "/" in new and old.rsplit("/", 1)[1] == new.rsplit("/", 1)[1]
        )
    )


def _matches_binary_pair(
    notice: tuple[str, str], git: tuple[str, str], mode: str | None
) -> bool:
    if mode == "new file mode":
        return notice == ("/dev/null", git[1]) and _same_file_paths(*git)
    if mode == "deleted file mode":
        return notice == (git[0], "/dev/null") and _same_file_paths(*git)
    return notice == git and "/dev/null" not in notice


def _valid_binary_notice(section: re.Match[str]) -> bool:
    git_pairs = tuple(_path_pairs(section["git_paths"]))
    return any(
        _matches_binary_pair(notice, git, section["binary_mode"])
        for notice in _path_pairs(section["binary_paths"], " and ")
        for git in git_pairs
    )


def _binary_row_size(prefix: str) -> int:
    return (
        ord(prefix) - ord("A") + 1 if prefix.isupper() else ord(prefix) - ord("a") + 27
    )


def _valid_binary_payload(payload: str) -> bool:
    # Each encoded row uses five characters per four bytes, with padding.
    return all(
        len(data) == 5 * ((_binary_row_size(prefix) + 3) // 4)
        for prefix, data in _BINARY_ROW.findall(payload)
    )


def _has_valid_nonempty_metadata(section: re.Match[str]) -> bool:
    if section["binary_paths"] is not None:
        return _valid_binary_notice(section)
    if section["binary_payload"] is not None:
        return _valid_binary_payload(section["binary_payload"])
    if "\nsimilarity index " in section[0]:
        return True
    return any(
        _same_file_paths(old, new) for old, new in _path_pairs(section["git_paths"])
    )


def _metadata_only_end(patch: str, offset: int) -> int | None:
    section = _METADATA_ONLY.match(patch, offset)
    if section is None:
        return None
    empty_id = section["new_empty"] or section["old_empty"]
    if empty_id is None:
        return section.end() if _has_valid_nonempty_metadata(section) else None
    if any(blob_id.startswith(empty_id) for blob_id in _EMPTY_BLOB_IDS):
        return section.end()
    return None


def _consume_files(patch: str) -> bool:
    offset = 0
    found_text = False
    while offset < len(patch):
        metadata_end = _metadata_only_end(patch, offset)
        if metadata_end is not None:
            offset = metadata_end
            continue
        header = _FILE_HEADERS.match(patch, offset)
        if header is None or not _valid_file_header(header):
            return False
        end = _consume_file(patch, header)
        if end is None:
            return False
        found_text = True
        offset = end
    return found_text

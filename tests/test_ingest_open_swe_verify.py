"""Offline checks for the sampled Open-SWE evidence gate."""

import json

import pytest

import ingest_open_swe_traces as ingest


@pytest.fixture
def cache(tmp_path, monkeypatch):
    path = tmp_path / "records.json"
    monkeypatch.setattr(ingest, "RECORDS_PATH", path)

    def write(records):
        path.write_text(json.dumps({"records": records}), encoding="utf-8")

    return write


def record(language, number):
    return {
        "id": f"{language.lower()}-{number:02}",
        "language": language,
        "patch": "--- a/example\n+++ b/example\n@@ -1 +1 @@\n-old\n+new\n",
        "validation": [{"detail": "test_patch present; reference_patch present"}],
        "license": "MIT",
    }


def test_verify_samples_both_languages_deterministically(cache):
    records = [
        record(language, i) for language in ("Python", "Rust") for i in range(40)
    ]
    cache(records)
    summary = ingest.stage_verify()
    cache(records[::-1])

    assert ingest.stage_verify() == summary
    assert summary["passed"]
    for language in ("python", "rust"):
        assert summary[f"{language}_sample_size"] == 20
        assert [check["id"] for check in summary[f"{language}_sample"]] == [
            f"{language}-{i:02}" for i in range(0, 40, 2)
        ]
    assert ingest.main(["--stage", "verify"]) == 0


def test_verify_reports_all_failed_checks(cache):
    python = record("Python", 0)
    del python["patch"]
    del python["validation"]
    rust = record("Rust", 0)
    rust["patch"] = "--- incomplete header"
    rust["validation"] = [{"detail": "reference_patch present but unverified"}]
    rust["license"] = "  "
    cache([rust, python])

    summary = ingest.stage_verify()
    assert not summary["passed"]
    assert summary["failed_ids"] == ["python-00", "rust-00"]
    assert summary["reason_totals"] == {
        "patch_is_unified_diff": 2,
        "reference_patch_present": 2,
        "license_nonempty": 1,
    }
    assert summary["missing_languages"] == []
    assert ingest.main(["--stage", "verify"]) == 1


def test_verify_rejects_header_only_patches(cache):
    python = record("Python", 0)
    python["patch"] = "diff --git \n"
    rust = record("Rust", 0)
    rust["patch"] = "--- a/example\n+++ b/example\n"
    cache([python, rust])

    summary = ingest.stage_verify()
    assert summary["failed_ids"] == ["python-00", "rust-00"]
    assert summary["reason_totals"] == {"patch_is_unified_diff": 2}
    assert ingest.main(["--stage", "verify"]) == 1


@pytest.mark.parametrize(
    "patch",
    [
        "--- a/example\n+++ b/example\n@@ -1,2 +1,2 @@\n-old",
        "--- a/example\n+++ b/example\n@@ -1 +1 @@\n-old\n+new\n@@ -3 +3 @@\n-old\n",
        "--- a/first\n+++ b/first\n@@ -1,2 +1,2 @@\n-old\n+new\n"
        "--- a/second\n+++ b/second\n@@ -10 +10 @@\n-old\n+new\n",
        "--- a/example\n+++ b/example\n@@ -1," + "9" * 4301 + " +1 @@\n-old\n+new\n",
    ],
)
def test_verify_rejects_incomplete_hunks(cache, patch):
    python = record("Python", 0)
    python["patch"] = patch
    cache([python, record("Rust", 0)])

    summary = ingest.stage_verify()
    assert summary["failed_ids"] == ["python-00"]
    assert summary["reason_totals"] == {"patch_is_unified_diff": 1}
    assert ingest.main(["--stage", "verify"]) == 1


@pytest.mark.parametrize(
    "suffix",
    [
        "+extra\n",
        "diff --git a/second b/second\n--- a/second\n+++ b/second\n",
    ],
)
def test_verify_rejects_unconsumed_diff_lines(cache, suffix):
    python = record("Python", 0)
    python["patch"] += suffix
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["failed_ids"] == ["python-00"]


def test_verify_rejects_incomplete_file_before_valid_diff(cache):
    python = record("Python", 0)
    python["patch"] = "diff --git a/broken b/broken\n--- a/broken\n" + python["patch"]
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["failed_ids"] == ["python-00"]


def test_verify_accepts_multiple_git_diff_sections(cache):
    python = record("Python", 0)
    python["patch"] += (
        "diff --git a/second b/second\n"
        "index 1234567..890abcd 100644\n"
        "--- a/second\n+++ b/second\n@@ -1 +1 @@\n-old\n+new\n"
    )
    cache([python, record("Rust", 0)])

    assert ingest.main(["--stage", "verify"]) == 0


def test_verify_accepts_complete_hunk_without_terminal_lf(cache):
    python = record("Python", 0)
    python["patch"] = "--- a/example\n+++ b/example\n@@ -1 +1 @@\n-old\n+new"
    cache([python, record("Rust", 0)])

    assert ingest.main(["--stage", "verify"]) == 0


@pytest.mark.parametrize(
    "body",
    [
        "--- before\n+++ after\n",
        "-old\n\\ No newline at end of file\n+new\n\\ No newline at end of file\n",
        "-old\n+new\n\\ No newline at end of file",
    ],
)
def test_verify_accepts_literal_header_like_lines_and_no_newline_marker(cache, body):
    python = record("Python", 0)
    python["patch"] = "--- a/example\n+++ b/example\n@@ -1 +1 @@\n" + body
    cache([python, record("Rust", 0)])

    assert ingest.main(["--stage", "verify"]) == 0


@pytest.mark.parametrize(
    "body",
    [
        "\\ No newline at end of file\n-old\n+new\n",
        "-old\n\\ No newline at end of file\n\\ No newline at end of file\n+new\n",
    ],
)
def test_verify_rejects_orphan_no_newline_markers(cache, body):
    python = record("Python", 0)
    python["patch"] = "--- a/example\n+++ b/example\n@@ -1 +1 @@\n" + body
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["failed_ids"] == ["python-00"]


def test_verify_accepts_mode_change_alongside_text_hunk(cache):
    python = record("Python", 0)
    python["patch"] += (
        "diff --git a/script b/script\nold mode 100644\nnew mode 100755\n"
    )
    cache([python, record("Rust", 0)])

    assert ingest.main(["--stage", "verify"]) == 0


def test_verify_accepts_rename_alongside_text_hunk(cache):
    python = record("Python", 0)
    python["patch"] = (
        "diff --git a/old.py b/new.py\n"
        "similarity index 100%\nrename from old.py\nrename to new.py\n"
        "diff --git a/example b/example\n" + python["patch"]
    )
    cache([python, record("Rust", 0)])

    assert ingest.main(["--stage", "verify"]) == 0


@pytest.mark.parametrize(
    "mode, hunk",
    [
        ("new file mode 100644", "--- /dev/null\n+++ b/example\n@@ -0,0 +1 @@\n+new\n"),
        (
            "deleted file mode 100644",
            "--- a/example\n+++ /dev/null\n@@ -1 +0,0 @@\n-old\n",
        ),
    ],
)
def test_verify_requires_dev_null_for_file_creation_and_deletion(cache, mode, hunk):
    python = record("Python", 0)
    prefix = f"diff --git a/example b/example\n{mode}\n"
    python["patch"] = prefix + python["patch"]
    rust = record("Rust", 0)
    cache([python, rust])
    assert ingest.stage_verify()["failed_ids"] == ["python-00"]

    python["patch"] = prefix + hunk
    cache([python, rust])
    assert ingest.main(["--stage", "verify"]) == 0


@pytest.mark.parametrize(
    "patch, passed",
    [
        (
            "--- a/a\n+++ b/a\n@@ -1 +1 @@\n-old\n+new\n@@ -2 +1,0 @@\n-old\n",
            True,
        ),
        (
            "--- a/a\n+++ b/a\n@@ -1,2 +1,2 @@\n-old\n\\ No newline at end of file\n"
            "-old\n+new\n+new\n",
            False,
        ),
        (
            "--- a/a\n+++ b/a\n@@ -1 +1 @@\n-old\n\\ No newline at end of file\n+new\n"
            "@@ -3 +3 @@\n-old\n+new\n",
            False,
        ),
        (
            "--- /dev/null\n+++ b/a\n@@ -1 +1 @@\n-old\n+new\n",
            False,
        ),
        (
            "diff --git a/a b/a\nnew file mode 100644\ndeleted file mode 100644\n"
            "--- /dev/null\n+++ /dev/null\n@@ -1 +1 @@\n-old\n+new\n",
            False,
        ),
    ],
)
def test_verify_checks_file_ranges_and_eof(cache, patch, passed):
    python = record("Python", 0)
    python["patch"] = patch
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["passed"] is passed


@pytest.mark.parametrize(
    "metadata",
    [
        "new file mode 100644\nindex 0000..e69de29\n",
        "deleted file mode 100644\nindex e69de29..0000000\n",
    ],
)
def test_verify_accepts_empty_file_metadata_with_text_edit(cache, metadata):
    python = record("Python", 0)
    python["patch"] += "diff --git a/empty b/empty\n" + metadata
    cache([python, record("Rust", 0)])

    assert ingest.main(["--stage", "verify"]) == 0


@pytest.mark.parametrize(
    "git_header, metadata, passed",
    [
        (
            'diff --git "a/old.py" "b/new.py"\n',
            "old mode 100644\nnew mode 100755\n"
            "similarity index 100%\nrename from old.py\nrename to new.py\n",
            True,
        ),
        (
            "diff --git bogus\n",
            "similarity index 100%\nrename from old.py\nrename to new.py\n",
            False,
        ),
        (
            "diff --git a/example b/example\n",
            "old mode garbage\nnew mode garbage\n",
            False,
        ),
    ],
)
def test_verify_checks_git_headers_and_modes(cache, git_header, metadata, passed):
    python = record("Python", 0)
    if "rename from" in metadata:
        python["patch"] = (
            git_header + metadata + "diff --git a/example b/example\n" + python["patch"]
        )
    else:
        python["patch"] = git_header + metadata + python["patch"]
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["passed"] is passed


def test_verify_rejects_invalid_empty_blob_prefix(cache):
    python = record("Python", 0)
    python["patch"] += (
        "diff --git a/empty b/empty\nnew file mode 100644\nindex 00000000..e69de290\n"
    )
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["failed_ids"] == ["python-00"]


@pytest.mark.parametrize(
    "patch",
    [
        "--- /dev/null\n+++ b/a\n@@ -7,0 +1 @@\n+new\n",
        "--- a/a\n+++ b/a\n@@ -1 +1 @@\n-old\n\\ No newline at end of file\n+new\n"
        "@@ -7,0 +2 @@\n+more\n",
    ],
)
def test_verify_rejects_ranges_past_absent_side_or_eof(cache, patch):
    python = record("Python", 0)
    python["patch"] = patch
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["failed_ids"] == ["python-00"]


def test_verify_requires_git_header_for_ambiguous_plain_hunk_boundary(cache):
    python = record("Python", 0)
    python["patch"] = (
        "--- a/example\n+++ b/example\n@@ -1 +1 @@\n--- before\n+++ after\n"
        "@@ -3 +3 @@\n-old\n+new\n"
    )
    rust = record("Rust", 0)
    cache([python, rust])
    assert ingest.stage_verify()["failed_ids"] == ["python-00"]

    python["patch"] = "diff --git a/example b/example\n" + python["patch"]
    cache([python, rust])
    assert ingest.main(["--stage", "verify"]) == 0


@pytest.mark.parametrize(
    "header, passed",
    [
        ("diff --git example example\n", True),
        ("diff --git a/example b/example\nindex aaaa..bbbb garbage\n", False),
        ("diff --git a/example b/example\nrename from y\nrename to z\n", False),
    ],
)
def test_verify_checks_extended_text_headers(cache, header, passed):
    python = record("Python", 0)
    patch = python["patch"]
    if header == "diff --git example example\n":
        patch = patch.replace("a/example", "example").replace("b/example", "example")
    python["patch"] = header + patch
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["passed"] is passed


def test_verify_accepts_binary_notice_alongside_text_hunk(cache):
    python = record("Python", 0)
    python["patch"] += (
        "diff --git a/file.bin b/file.bin\nindex aaaa..bbbb 100644\n"
        "Binary files a/file.bin and b/file.bin differ\n"
    )
    cache([python, record("Rust", 0)])

    assert ingest.main(["--stage", "verify"]) == 0


@pytest.mark.parametrize(
    "patch",
    [
        "--- a/a\n+++ b/a\n@@ -1 +1 @@\n-old\n+new\n@@ -3 +8 @@\n-old\n+new\n",
        "--- /dev/null\n+++ b/a\n@@ -0,0 +7 @@\n+new\n",
    ],
)
def test_verify_rejects_unequal_gaps_between_hunks(cache, patch):
    python = record("Python", 0)
    python["patch"] = patch
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["failed_ids"] == ["python-00"]


@pytest.mark.parametrize(
    "metadata, notice, passed",
    [
        ("new file mode 100644\n", "/dev/null and b/file.bin", True),
        ("deleted file mode 100644\n", "a/file.bin and /dev/null", True),
        ("old mode 100644\nnew mode 100755\n", "a/file.bin and b/file.bin", True),
        ("", "/dev/null and /dev/null", False),
        ("", "a/other.bin and b/other.bin", False),
    ],
)
def test_verify_checks_binary_paths_and_modes(cache, metadata, notice, passed):
    python = record("Python", 0)
    python["patch"] += (
        f"diff --git a/file.bin b/file.bin\n{metadata}Binary files {notice} differ\n"
    )
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["passed"] is passed


def test_verify_rejects_incomplete_mode_only_header_with_spaces(cache):
    python = record("Python", 0)
    python["patch"] += "diff --git a/my file\nold mode 100644\nnew mode 100755\n"
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["failed_ids"] == ["python-00"]


def test_verify_preserves_trailing_spaces_in_rename_paths(cache):
    python = record("Python", 0)
    python["patch"] = (
        "diff --git a/old name  b/new\nrename from old name \nrename to new\n"
        "--- a/old name \t\n+++ b/new\n@@ -1 +1 @@\n-old\n+new\n"
    )
    cache([python, record("Rust", 0)])

    assert ingest.main(["--stage", "verify"]) == 0


@pytest.mark.parametrize(
    "section, passed",
    [
        (
            "diff --git a/example  b/example \n"
            "--- a/example \t\n+++ b/example \t\n@@ -1 +1 @@\n-old\n+new\n",
            True,
        ),
        (
            "diff --git a/example   \n"
            "--- a/example\n+++ b/example\n@@ -1 +1 @@\n-old\n+new\n",
            False,
        ),
        (
            "diff --git a/rock and roll.bin b/rock and roll.bin\n"
            "Binary files a/rock and roll.bin and b/rock and roll.bin differ\n",
            True,
        ),
        (
            "diff --git left/tree/tool.sh right/tool.sh\nold mode 100644\nnew mode 100755\n",
            True,
        ),
        (
            "diff --git a/other.bin b/file.bin\nnew file mode 100644\n"
            "Binary files /dev/null and b/file.bin differ\n",
            False,
        ),
        (
            "diff --git a/file.bin b/other.bin\ndeleted file mode 100644\n"
            "Binary files a/file.bin and /dev/null differ\n",
            False,
        ),
        # git diff --no-index --binary /dev/null fixture.bin (three binary bytes)
        (
            "diff --git a/fixture.bin b/fixture.bin\nnew file mode 100644\nindex 0000000000000000000000000000000000000000..494b1410a95b9ef0a980c33411fbf7d564472741\nGIT binary patch\nliteral 3\nKcmZQz{0{&D1OWj6\n\nliteral 0\nHcmV?d00001\n\n",
            True,
        ),
        (
            "diff --git a/fixture.bin b/fixture.bin\nnew file mode 100644\nindex 0000000000000000000000000000000000000000..494b1410a95b9ef0a980c33411fbf7d564472741\nGIT binary patch\nliteral 3\nzcmZQz{0{&D1OWj6\n\nliteral 0\nHcmV?d00001\n\n",
            False,
        ),
    ],
)
def test_verify_checks_git_path_boundaries_and_binary_payloads(cache, section, passed):
    python = record("Python", 0)
    python["patch"] += section
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["passed"] is passed


def test_verify_rejects_context_only_hunks(cache):
    python = record("Python", 0)
    python["patch"] = "--- a/example\n+++ b/example\n@@ -1 +1 @@\n unchanged\n"
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["failed_ids"] == ["python-00"]


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_verify_preserves_form_feeds_within_diff_lines(cache, ending):
    python = record("Python", 0)
    python["patch"] = ending.join(
        ["--- a/example", "+++ b/example", "@@ -1 +1 @@", "-old\ftext", "+new", ""]
    )
    cache([python, record("Rust", 0)])

    assert ingest.main(["--stage", "verify"]) == 0


@pytest.mark.parametrize("language, missing", [("Rust", "Python"), ("Python", "Rust")])
def test_verify_reports_missing_language(cache, language, missing):
    cache([record(language, 0)])

    summary = ingest.stage_verify()
    assert not summary["passed"]
    assert summary["failed_ids"] == []
    assert summary["missing_languages"] == [missing]
    assert summary[f"{missing.lower()}_sample_size"] == 0
    assert ingest.main(["--stage", "verify"]) == 1


def test_verify_without_cache_fails_offline(cache):
    assert ingest.main(["--stage", "verify"]) == 1
    assert ingest.stage_verify()["missing_languages"] == ["Python", "Rust"]


def test_all_reports_verification_failure_and_skips_split(cache, tmp_path, monkeypatch):
    cache([record("Rust", 0)])
    report_path = tmp_path / "report.json"
    monkeypatch.setattr(ingest, "REPORT_PATH", report_path)

    def unexpected_split():
        pytest.fail("split ran after failed verification")

    monkeypatch.setattr(
        ingest,
        "STAGE_FUNCS",
        {"verify": ingest.stage_verify, "split": unexpected_split},
    )

    assert ingest.main(["--stage", "all"]) == 1
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["verify"]["missing_languages"] == ["Python"]
    assert report["split"] is None


_GIT_BINARY_ADDITION = (
    "diff --git a/p.bin b/p.bin\nnew file mode 100644\n"
    "index 0000000..494b141\nGIT binary patch\n"
    "literal 3\nKcmZQz{0{&D1OWj6\n\nliteral 0\nHcmV?d00001\n\n"
)
_BINARY_MOVE = (
    "diff --git a/old.bin b/new.bin\nsimilarity index 99%\n"
    "rename from old.bin\nrename to new.bin\nindex aaaa..bbbb 100644\n"
)


@pytest.mark.parametrize(
    "section, passed",
    [
        (_GIT_BINARY_ADDITION[:-1], True),
        (_GIT_BINARY_ADDITION.replace("literal 3", "literal 300"), False),
        (_GIT_BINARY_ADDITION.replace("literal 3", "literal 999999999999"), False),
        (_GIT_BINARY_ADDITION.split("literal 3")[0] + "literal 1\nA00000\n\n", False),
        (_GIT_BINARY_ADDITION.replace("a/p.bin", "a/other.bin"), False),
        (_BINARY_MOVE + "Binary files a/old.bin and b/new.bin differ\n", True),
        (
            _BINARY_MOVE
            + "GIT binary patch"
            + _GIT_BINARY_ADDITION.partition("GIT binary patch")[2],
            True,
        ),
        (
            _BINARY_MOVE.replace("rename from old.bin", "rename from unrelated.bin")
            + "Binary files a/old.bin and b/new.bin differ\n",
            False,
        ),
        ("diff --git a/old/tool b/new/tool\nold mode 100644\nnew mode 100755\n", False),
        (
            "diff --git a/foo b/foo\n--- a/bar\n+++ b/bar\n@@ -1 +1 @@\n-old\n+new\n",
            False,
        ),
        ("--- a/example\n+++ b/example\n@@ -1,2 +1,2 @@\n\n-old\n+new\n", True),
    ],
)
def test_verify_checks_binary_streams_and_section_consistency(cache, section, passed):
    python = record("Python", 0)
    python["patch"] += section
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["passed"] is passed


@pytest.mark.parametrize(
    "patch, passed",
    [
        ("diff --git a/file b/file\nold mode 100644\nnew mode 100755\n", True),
        ("diff --git a/file b/file\nnew file mode 100644\nindex 0000..e69d\n", True),
        (
            "diff --git a/old b/new\nsimilarity index 100%\nrename from old\nrename to new\n",
            True,
        ),
        (
            "diff --git a/old b/new\nsimilarity index 100%\nrename from unrelated\nrename to new\n",
            False,
        ),
    ],
)
def test_verify_checks_standalone_metadata_sections(cache, patch, passed):
    python = record("Python", 0)
    python["patch"] = patch
    cache([python, record("Rust", 0)])

    assert ingest.stage_verify()["passed"] is passed

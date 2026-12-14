"""The private-files report the deploy prints: counts only, and a warning that says what to do."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ihub.private_files import report
from ihub.settings import Settings

# Root reads every file whatever its mode, so the unreadable cases cannot be set up as root.
needs_non_root = pytest.mark.skipif(os.geteuid() == 0, reason="root can read any file")


def settings_for(tmp_path: Path) -> Settings:
    folder = tmp_path / "students"
    folder.mkdir()
    return Settings(
        ihub_student_records_dir=folder,
        ihub_staff_roster_path=tmp_path / "staff_roster.csv",
    )


def test_readable_extracts_are_counted_without_their_names(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    for name in ("secret-a.xlsx", "secret-b.xlsx", "~$secret-a.xlsx", "notes.txt"):
        (settings.ihub_student_records_dir / name).write_bytes(b"x")
    (tmp_path / "staff_roster.csv").write_text("name\n")
    lines = report(settings)
    assert lines == ["student extracts: 2 of 2 readable", "staff roster: readable"]
    assert "secret" not in " ".join(lines)


def test_no_extracts_is_a_warning_not_an_error(tmp_path: Path) -> None:
    lines = report(settings_for(tmp_path))
    assert lines[0].startswith("warning: no student extracts")
    assert lines[1] == "staff roster: none"


def test_a_missing_folder_reads_as_no_extracts(tmp_path: Path) -> None:
    settings = Settings(
        ihub_student_records_dir=tmp_path / "absent",
        ihub_staff_roster_path=tmp_path / "absent.csv",
    )
    assert report(settings)[0].startswith("warning: no student extracts")


@needs_non_root
def test_an_unreadable_extract_is_named_by_count_with_the_fix(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    good = settings.ihub_student_records_dir / "a.xlsx"
    bad = settings.ihub_student_records_dir / "b.xlsx"
    good.write_bytes(b"x")
    bad.write_bytes(b"x")
    bad.chmod(0)
    lines = report(settings)
    assert lines[0] == "student extracts: 1 of 2 readable"
    assert lines[1].startswith("warning: 1 student extract cannot be read by the app")
    assert "chown 10001:10001" in lines[1]


@needs_non_root
def test_a_folder_the_app_cannot_open_is_not_mistaken_for_an_empty_one(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    (settings.ihub_student_records_dir / "a.xlsx").write_bytes(b"x")
    settings.ihub_student_records_dir.chmod(0)
    try:
        assert report(settings)[0].startswith(
            "warning: the student extracts folder cannot be opened"
        )
    finally:
        settings.ihub_student_records_dir.chmod(0o700)


@needs_non_root
def test_an_unreadable_roster_is_a_warning(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    roster = tmp_path / "staff_roster.csv"
    roster.write_text("name\n")
    roster.chmod(0)
    assert report(settings)[-1].startswith("warning: the staff roster cannot be read")

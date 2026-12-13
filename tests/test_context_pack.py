"""Tests for scripts/make_context_pack.py (the context pack for Claude chats)."""

import importlib.util
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "make_context_pack", ROOT / "scripts" / "make_context_pack.py"
)
pack_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pack_module)


def test_pack_has_every_section_and_fits() -> None:
    pack = pack_module.build()
    for heading in (
        "## How to use this pack",
        "## Project",
        "## Architecture",
        "## Conventions",
        "## Roadmap and status",
        "## Open issues",
        "## Deployment",
        "## Folder tree",
        "## Key Python interfaces",
        "## dbt models",
        "## Source settings",  # the last section: if it is cut, the pack is too long
    ):
        assert heading in pack
    assert len(pack) <= pack_module.MAX_CHARS
    assert "Pack cut at" not in pack
    assert "class `Connector(ABC)`" in pack


def test_pack_shortens_interfaces_instead_of_cutting_sections(monkeypatch) -> None:
    # As the code grows, the longest interface lists give way; later sections stay whole.
    full = len(pack_module.build())
    monkeypatch.setattr(pack_module, "MAX_CHARS", full - 4_000)
    pack = pack_module.build()
    assert len(pack) <= pack_module.MAX_CHARS
    assert "Pack cut at" not in pack
    assert "## Source settings" in pack
    assert "lines left out to fit; ask for the file" in pack
    assert "class `Connector(ABC)`" in pack


def test_tree_summarises_test_modules_in_one_line() -> None:
    tree = pack_module.folder_tree()
    assert "test_context_pack.py" not in tree
    assert "test_*.py (" in tree
    assert tree.splitlines()[tree.splitlines().index("tests/") + 1].startswith("  test_*.py (")


def test_open_issues_skip_pull_requests(tmp_path: Path) -> None:
    issues = [
        {"number": 7, "title": "OpenAlex connector", "labels": [{"name": "connector"}]},
        {"number": 8, "title": "A pull request", "labels": [], "pull_request": {}},
    ]
    path = tmp_path / "issues.json"
    path.write_text(json.dumps(issues))
    text = pack_module.open_issues(path)
    assert "#7 OpenAlex connector [connector]" in text
    assert "pull request" not in text


def test_zip_contains_pack_and_student_docs(tmp_path: Path, monkeypatch) -> None:
    out, zipped = tmp_path / "context-pack.md", tmp_path / "pack.zip"
    monkeypatch.setattr("sys.argv", ["make_context_pack", "--out", str(out), "--zip", str(zipped)])
    pack_module.main()
    names = zipfile.ZipFile(zipped).namelist()
    assert "ihub-context-pack/context-pack.md" in names
    assert "ihub-context-pack/STUDENT_GUIDE.md" in names

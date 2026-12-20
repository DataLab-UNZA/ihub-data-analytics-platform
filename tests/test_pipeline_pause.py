"""The weekly refresh can be paused for a few days, and the pause ends by itself."""

import importlib.util
import sys
from datetime import date
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "pipeline_pause.py"
_SPEC = importlib.util.spec_from_file_location("pipeline_pause", _PATH)
assert _SPEC is not None
assert _SPEC.loader is not None
pause = importlib.util.module_from_spec(_SPEC)
sys.modules["pipeline_pause"] = pause
_SPEC.loader.exec_module(pause)

SATURDAY = date(2026, 12, 19)
MONDAY = date(2026, 12, 21)


def test_a_scheduled_run_is_skipped_until_the_pause_date_has_passed() -> None:
    assert pause.decide("schedule", "2026-12-21", SATURDAY).run is False
    assert pause.decide("schedule", "2026-12-21", MONDAY).run is False  # the date itself is paused
    assert pause.decide("schedule", "2026-12-21", date(2026, 12, 22)).run is True  # ends by itself


def test_no_pause_or_a_blank_one_lets_the_run_go_ahead() -> None:
    assert pause.decide("schedule", "", MONDAY).run is True
    assert pause.decide("schedule", "   ", MONDAY).run is True


def test_a_run_started_by_hand_is_never_held_back() -> None:
    assert pause.decide("workflow_dispatch", "2099-01-01", MONDAY).run is True


def test_a_value_that_is_not_a_date_is_ignored_rather_than_pausing_for_good() -> None:
    decision = pause.decide("schedule", "next week", MONDAY)
    assert decision.run is True
    assert "not a date" in decision.reason


def test_the_coming_monday_is_found_from_any_day() -> None:
    assert pause.next_monday(SATURDAY) == MONDAY
    assert pause.next_monday(MONDAY) == MONDAY
    assert pause.next_monday(date(2026, 12, 22)) == date(2026, 12, 28)


def test_the_gate_writes_its_answer_for_the_next_job(tmp_path: Path) -> None:
    output, summary = tmp_path / "output", tmp_path / "summary"
    environment = {
        "EVENT": "schedule",
        "PIPELINE_PAUSED_UNTIL": "2026-12-21",
        "GITHUB_OUTPUT": str(output),
        "GITHUB_STEP_SUMMARY": str(summary),
    }
    assert pause.check(environment, MONDAY).run is False
    assert output.read_text() == "run=false\n"
    assert "Paused until 2026-12-21" in summary.read_text()


def test_pausing_to_a_past_date_or_a_bad_date_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        pause.parse_date("21/12/2026")
    assert pause.main(["pause", "--until", "2020-01-01"]) == 1
    assert "in the past" in capsys.readouterr().err

"""challenge_verdict is pure python — runnable without models or numpy imports
resolving (main.py imports numpy; the repo venv has it)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.challenge import challenge_verdict

STRAIGHT = [0.01, -0.02, 0.0, 0.01]


def test_correct_left_turn_passes():
    v = challenge_verdict("turn_left", STRAIGHT + [0.1, 0.25, 0.4, 0.2, 0.05], [1] * 9)
    assert v == {"ok": True, "observed": "left", "issue": None}


def test_correct_right_turn_passes():
    v = challenge_verdict("turn_right", STRAIGHT + [-0.2, -0.35, -0.1], [1] * 7)
    assert v["ok"] is True


def test_wrong_direction_reports_observed():
    v = challenge_verdict("turn_right", STRAIGHT + [0.2, 0.4, 0.3], [1] * 7)
    assert v == {"ok": False, "observed": "left", "issue": "wrong_direction"}


def test_no_motion_is_no_turn():
    v = challenge_verdict("turn_left", STRAIGHT + [0.02, 0.03, 0.01], [1] * 7)
    assert v["issue"] == "no_turn"


def test_started_turned_baseline_relative():
    # Head starts offset (0.2) and turns further left: still a left turn.
    v = challenge_verdict("turn_left", [0.2, 0.21, 0.35, 0.5, 0.3], [1] * 5)
    assert v["ok"] is True


def test_multiple_faces_flagged():
    v = challenge_verdict("turn_left", STRAIGHT + [0.4], [2, 2, 1, 2, 1])
    assert v["issue"] == "multiple_faces"


def test_no_face_flagged():
    assert challenge_verdict("turn_left", [], [0, 0, 0])["issue"] == "no_face"


def test_both_ways_clip_never_passes():
    # Replay footage that turns BOTH ways to satisfy either prompt: equal
    # peaks must not pass on the tie (dominance margin).
    yaws = STRAIGHT + [0.3, -0.3, 0.3, -0.3]
    assert challenge_verdict("turn_left", yaws, [1] * len(yaws))["ok"] is False
    assert challenge_verdict("turn_right", yaws, [1] * len(yaws))["ok"] is False

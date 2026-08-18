"""Active-liveness challenge verification: did the head turn the prompted way?
Pure python over the per-frame yaw sequence so it tests without models."""

# ponytail: 0.15 inter-eye units ≈ a deliberate ~25° turn; raise if nodding or
# glancing false-passes, lower if honest turns get "no_turn".
TURN_T = 0.15


def challenge_verdict(prompt: str, yaws: list[float], face_counts: list[int]) -> dict:
    """Verdict over the yaw sequence (baseline-relative, so starting slightly
    turned doesn't skew it). Positive yaw = subject turned to THEIR left.
    Returns {ok, observed: left|right|none, issue: None|wrong_direction|no_turn|
    multiple_faces|no_face}."""
    frames_with_face = [c for c in face_counts if c > 0]
    if not frames_with_face or not yaws:
        return {"ok": False, "observed": "none", "issue": "no_face"}
    if sum(1 for c in face_counts if c > 1) > len(face_counts) * 0.3:
        return {"ok": False, "observed": "none", "issue": "multiple_faces"}
    head = yaws[: max(2, len(yaws) // 4)]  # pre-turn frames from the hold-still burst
    baseline = sorted(head)[len(head) // 2]
    left_peak = max((y - baseline for y in yaws), default=0.0)   # + = their left
    right_peak = max((baseline - y for y in yaws), default=0.0)  # - = their right
    wanted, other = (left_peak, right_peak) if prompt == "turn_left" else (right_peak, left_peak)
    # Dominance margin, not a bare >=: a clip that turns BOTH ways (replay
    # footage built to satisfy either prompt) must not pass on a tie.
    if wanted >= TURN_T and wanted >= other + 0.5 * TURN_T:
        return {"ok": True, "observed": "left" if prompt == "turn_left" else "right", "issue": None}
    if other >= TURN_T:
        return {"ok": False, "observed": "right" if prompt == "turn_left" else "left", "issue": "wrong_direction"}
    return {"ok": False, "observed": "none", "issue": "no_turn"}

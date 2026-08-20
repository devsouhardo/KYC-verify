"""Tamper-signal fusion (G2.4). services/face/app/tamper.py (G2.2/G2.3) scores
six independent signals per document; this combines them into the single
tamper_probability the extract pipeline stores on the session and decide()
gates on. Fusion lives API-side so the threshold stays level-config driven
like every other decision gate (golden rule: thresholds never live in code)."""

# Weighted-max: the strongest weighted signal drives the score, never diluted
# by averaging against unrelated clean signals. copy_move/splicing are direct
# manipulation evidence (full weight); EXIF/compression signals are
# corroborating-only — honest recompression (messaging apps, canvas
# re-encode) can trip them alone, so they can't reach the hard-reject floor
# by themselves.
SIGNAL_WEIGHTS = {
    "copy_move": 1.0,
    "splicing": 1.0,
    "double_compression": 0.85,
    "ela_hotspot": 0.75,
    "exif_software": 0.5,
    "missing_camera_metadata": 0.5,
}


def fuse(signals: dict) -> float:
    """{signal_name: score in [0,1]} -> single tamper_probability in [0,1]."""
    if not signals:
        return 0.0
    return round(max(min(1.0, score * SIGNAL_WEIGHTS.get(name, 1.0)) for name, score in signals.items()), 4)


def demo() -> None:
    assert fuse({}) == 0.0
    assert fuse({"copy_move": 0.9, "exif_software": 1.0}) == 0.9  # strongest weighted signal wins
    assert fuse({"exif_software": 1.0}) == 0.5  # a weak signal alone stays under the hard-reject floor
    assert fuse({"splicing": 1.0}) == 1.0


if __name__ == "__main__":
    demo()
    print("ok")

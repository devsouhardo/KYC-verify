"""Tamper-signal fusion (G2.4). services/face/app/tamper.py (G2.2/G2.3) scores
six independent signals per document; this combines them into the single
tamper_probability the extract pipeline stores on the session and decide()
gates on. Fusion lives API-side so the threshold stays level-config driven
like every other decision gate (golden rule: thresholds never live in code)."""

# Noisy-OR: each weighted signal is treated as independent evidence of
# tampering; combined probability is 1 - the chance every signal is wrong.
# One strong signal alone can still saturate near 1.0, but several moderate,
# independently-suspicious signals compound into a high score too -- a single
# raw signal rarely clears the PDF's 0.8 hard-reject bar by itself (each was
# tuned per-signal for a strict false-positive guarantee, see tamper.py's
# module docstring in services/face), so requiring genuine aggregation is what
# makes the combined score usable as a hard-reject gate at all (measured
# against e2e/fixtures/tamper/manifest.json: services/face/eval/
# run_tamper_eval.py --fused). copy_move/splicing are direct manipulation
# evidence (full weight); EXIF/compression signals are corroborating-only --
# honest recompression (messaging apps, canvas re-encode) can trip them
# alone, so their weight keeps a lone EXIF/compression hit well under 0.8.
SIGNAL_WEIGHTS = {
    "copy_move": 1.0,
    "splicing": 1.0,
    "double_compression": 0.85,
    "ela_hotspot": 0.75,
    "exif_software": 0.5,
    "missing_camera_metadata": 0.5,
}
# ponytail: recall at the 0.8 hard-reject bar is low (~8% on the G2.1 manifest,
# precision 1.0 -- see the PR's eval output) because the upstream per-signal
# detectors were themselves tuned for a strict zero-false-positive guarantee,
# not for headroom under a fusion threshold. Raising recall means either
# retuning those signals (G2.2/G2.3 territory) or adding a second, lower
# tamper_review threshold that routes to manual review instead of declining --
# not in this issue's scope (PDF only specifies the hard-reject bar).


def fuse(signals: dict) -> float:
    """{signal_name: score in [0,1]} -> single tamper_probability in [0,1]."""
    if not signals:
        return 0.0
    p_clean = 1.0
    for name, score in signals.items():
        weighted = min(1.0, max(0.0, score) * SIGNAL_WEIGHTS.get(name, 1.0))
        p_clean *= 1.0 - weighted
    return round(1.0 - p_clean, 4)


def demo() -> None:
    assert fuse({}) == 0.0
    assert fuse({"splicing": 1.0}) == 1.0
    assert fuse({"exif_software": 1.0}) == 0.5  # a lone weak signal stays under the hard-reject floor
    # Two moderate, independently-suspicious signals compound higher than either alone.
    assert fuse({"copy_move": 0.6, "double_compression": 0.6}) > 0.6


if __name__ == "__main__":
    demo()
    print("ok")

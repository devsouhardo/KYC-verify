"""MiniFASNet's frame floor: one scored frame must still produce a verdict.

Until this test existed, evaluate() bailed out at `len(scores) < 2` while its
only caller — main.py:_pad_score — hands it exactly ONE frame per call. So
score was None on every call in every environment, main.py fell through to
`float(face.confidence)`, and passive liveness was detector confidence (which
a printed photo maxes out) for the entire life of the baked pad.onnx. Delete
the `if not scores:` branch's one-frame tolerance and the first two cases go
red; that is the failure this file catches.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.config import Settings
from app.pad_adapter import MiniFasModelConfig, MiniFasNetOnnxAdapter


def _adapter(scores: list[float]) -> MiniFasNetOnnxAdapter:
    """Adapter with the ONNX boundary stubbed out — the aggregation and the
    live/spoof thresholding are the unit under test, not onnxruntime."""
    adapter = MiniFasNetOnnxAdapter(Settings())
    adapter._session = object()  # non-None: _load() short-circuits, no model needed
    adapter._config = MiniFasModelConfig(model_name="test-pad")
    values = iter(scores)
    adapter._score_frame = lambda frame: next(values)
    return adapter


def test_single_live_frame_scores():
    result = _adapter([0.97]).evaluate([object()])
    assert result.score == 0.97
    assert result.decision == "live"
    assert "passive_pad_insufficient_frames" not in result.warnings


def test_single_spoof_frame_is_called_spoof():
    # A print/replay attack is one frame away from an approve; the floor used
    # to swallow this verdict and hand back detector confidence instead.
    result = _adapter([0.10]).evaluate([object()])
    assert result.score == 0.10
    assert result.decision == "spoof"


def test_no_scored_frames_is_inconclusive():
    result = _adapter([]).evaluate([])
    assert result.score is None
    assert result.decision == "inconclusive"
    assert "passive_pad_insufficient_frames" in result.warnings

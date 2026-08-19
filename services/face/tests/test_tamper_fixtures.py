"""The tamper fixture manifest is ground truth for G2 evals — keep it honest."""

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
TAMPER_DIR = REPO_ROOT / "e2e" / "fixtures" / "tamper"

sys.path.insert(0, str(REPO_ROOT / "services" / "face" / "eval"))

import run_tamper_eval  # noqa: E402


def test_manifest_validates():
    result = subprocess.run(
        [sys.executable, str(TAMPER_DIR / "validate_tamper_manifest.py")],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_dummy_eval_sweep_is_monotonic():
    entries = json.loads((TAMPER_DIR / "manifest.json").read_text(encoding="utf-8"))
    scored = run_tamper_eval.run_evaluation(entries, TAMPER_DIR, run_tamper_eval.dummy_detect)
    rows = run_tamper_eval.sweep(scored, run_tamper_eval.DEFAULT_THRESHOLDS)

    assert len(scored) == len(entries)
    recalls = [row[5] for row in rows]
    assert recalls == sorted(recalls, reverse=True)
    assert all(0.0 <= row[4] <= 1.0 for row in rows)

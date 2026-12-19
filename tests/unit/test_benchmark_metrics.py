"""Regression cases for schema 2 benchmark aggregation and replay."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from tests.performance import benchmark_suite as suite
from tests.performance.verify_benchmark import verify, verify_row


def _sample(seconds: int, fp: int, fn: int) -> dict[str, Any]:
    return {
        "phase": "measured",
        "elapsed_ns": seconds * 10**9,
        "peak_rss_mb": None,
        "peak_tracemalloc_bytes": 2**20,
        "detected_formal_chapters": 10 + fp - fn,
        "false_splits": fp,
        "missed_splits": fn,
        "conservation_ok": not fn,
    }


def test_pool_counts_and_ignore_warmup_even_when_last_sample_is_perfect() -> None:
    warm = dict(_sample(100, 8, 8), phase="warmup")
    stats = suite.summarize([warm, _sample(3, 2, 1), _sample(1, 0, 0)], 10)
    assert stats["elapsed_mean_s"] == stats["elapsed_p50_s"] == 2
    assert stats["elapsed_p95_s"] == pytest.approx(2.9)
    assert stats["elapsed_stddev_s"] == pytest.approx(2**0.5)
    assert stats["false_discovery_pct"] == pytest.approx(200 / 21)
    assert stats["missed_split_pct"] == 5
    assert stats["conservation_passes"] == 1
    assert stats["peak_rss_max_mb"] is None
    assert stats["peak_tracemalloc_max_mb"] == 1


def test_empty_predictions_and_invalid_observations() -> None:
    stats = suite.summarize([_sample(1, 0, 10)], 10)
    assert stats["false_discovery_pct"] is None
    assert stats["missed_split_pct"] == 100
    assert stats["elapsed_stddev_s"] is None
    with pytest.raises(ValueError, match="measured"):
        suite.summarize([], 10)
    with pytest.raises(ValueError, match="Inconsistent"):
        suite.summarize([_sample(1, 0, 0)], 11)


def test_seed_is_stable_across_interpreters(tmp_path: Path) -> None:
    code = """
from pathlib import Path
import sys, hashlib
from tests.performance.benchmark_suite import CorpusSpec, generate_synthetic_corpus
spec = CorpusSpec("sample", 5000, 10, 2, "utf-8", False)
src, gt = generate_synthetic_corpus(spec, Path(sys.argv[1]))
print(hashlib.sha256(src.read_bytes()+gt.read_bytes()).hexdigest())
"""
    hashes = [
        subprocess.check_output(
            [sys.executable, "-c", code, str(tmp_path)],
            env={**os.environ, "PYTHONHASHSEED": seed},
        )
        for seed in ("1", "99")
    ]
    assert hashes[0] == hashes[1]


def test_checkpoint_replay_and_protection(tmp_path: Path) -> None:
    spec = replace(suite.CORPUS_SPECS[0], target_cjk_chars=8000, chapter_count=20, runs=1)
    output = tmp_path / "run.json"
    result = suite.run_benchmark_suite((spec,), output_json=output)
    assert result == json.loads(output.read_text(encoding="utf-8"))
    with pytest.raises(FileExistsError):
        suite.run_benchmark_suite((spec,), output_json=output)
    with pytest.raises(ValueError, match="five-corpus"):
        verify(result)
    row = result["results"][0]
    verify_row(row, spec, tmp_path)
    row["summary"]["elapsed_mean_s"] = -1
    with pytest.raises(ValueError, match="Summary"):
        verify_row(row, spec, tmp_path)
    row["samples"].pop()
    with pytest.raises(ValueError, match="Missing"):
        verify_row(row, spec, tmp_path)

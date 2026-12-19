"""CI smoke performance gate over a deterministic 500K-character synthetic novel."""

from __future__ import annotations

import json
import tracemalloc
from pathlib import Path

from aj_novel_importer.config import ImportConfig
from aj_novel_importer.services import import_project
from tests.performance.benchmark_suite import CorpusSpec, generate_synthetic_corpus

SMOKE_500K_SPEC = CorpusSpec(
    name="CI-Smoke-500K",
    target_cjk_chars=500_000,
    chapter_count=167,
    volume_count=2,
    encoding="utf-8",
    include_toc=False,
    expected_layout="volume_partitioned",
    runs=1,
    warmup=0,
)


def test_smoke_500k_conservation_accuracy_and_memory_ceiling(tmp_path: Path) -> None:
    """500K CJK corpus must conserve 100%, detect exact chapters, and stay well under budget."""
    novel_path, gt_path = generate_synthetic_corpus(SMOKE_500K_SPEC, tmp_path / "corpus")
    gt = json.loads(gt_path.read_text(encoding="utf-8"))

    tracemalloc.start()
    try:
        res = import_project(
            ImportConfig(
                source_path=novel_path,
                output_dir=tmp_path / "smoke_out",
                profile="aj-novel",
            )
        )
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    mf = res.manifest
    assert mf.integrity_report is not None
    assert mf.integrity_report.byte_coverage_complete is True
    assert mf.integrity_report.unassigned_gap_bytes == 0
    assert mf.integrity_report.content_conservation_verified is True

    pred_lines = {c.line_start for c in mf.chapters if c.section_kind != "front_matter"}
    true_lines = set(gt["expected_chapter_lines"])
    assert pred_lines == true_lines

    peak_traced_mb = peak_bytes / (1024 * 1024)
    # Streaming engine should keep Python heap peak far below 128 MB on a ~1.5 MB 500K file
    assert peak_traced_mb < 128.0

"""Unit tests for three-tier capacity management, layout decisions, and CJK statistics."""

from __future__ import annotations

import tracemalloc

import pytest

from aj_novel_importer.analysis.capacity import (
    BYTES_PER_MB,
    decide_storage_layout,
    evaluate_capacity,
    sample_memory_usage_mb,
)
from aj_novel_importer.analysis.statistics import (
    LineEndingAccumulator,
    compute_text_statistics,
)
from aj_novel_importer.exceptions import EXIT_CAPACITY_BLOCKED, CapacityBlockedError


def test_cjk_and_byte_dual_statistics_and_line_endings() -> None:
    sample = "\ufeff第一章 Hello 世界！〇\n"
    stats = compute_text_statistics(sample)
    # '第','一','章','世','界','〇' -> 6 CJK ideographs
    assert stats.cjk_char_count == 6
    assert stats.raw_char_count == len("第一章 Hello 世界！〇\n")
    assert stats.non_ws_char_count == len("第一章Hello世界！〇")

    acc = LineEndingAccumulator()
    acc.observe("crlf")
    acc.observe("crlf")
    acc.observe("lf")
    acc.observe("none")
    snap = acc.snapshot()
    assert snap.to_dict() == {"crlf": 2, "lf": 1, "cr": 0}


def test_three_tier_capacity_policies_warn_block_allow() -> None:
    # 1. Normal tier (< 20 MB source, < 100 MB project, <= 5000 chapters)
    normal = evaluate_capacity(
        total_source_bytes=6 * BYTES_PER_MB,
        total_materials_bytes=1 * BYTES_PER_MB,
        total_cjk_chars=2_000_000,
        total_chapters=650,
    )
    assert normal.capacity_tier == "normal"
    assert normal.storage_layout == "flat"
    assert normal.triggered_thresholds == ()

    # 2. Soft warning tier (25 MB >= 20 MB soft limit) under default 'warn' policy
    soft_warn = evaluate_capacity(
        total_source_bytes=25 * BYTES_PER_MB,
        large_file_policy="warn",
    )
    assert soft_warn.capacity_tier == "soft_warning"
    assert len(soft_warn.triggered_thresholds) == 1

    # 3. Same 25 MB under 'block' policy raises CapacityBlockedError (Exit Code 4)
    with pytest.raises(CapacityBlockedError) as exc_block:
        evaluate_capacity(
            total_source_bytes=25 * BYTES_PER_MB,
            large_file_policy="block",
        )
    assert exc_block.value.exit_code == EXIT_CAPACITY_BLOCKED

    # 4. Same 25 MB under 'allow' policy stays 'normal' without blocking
    allowed = evaluate_capacity(
        total_source_bytes=25 * BYTES_PER_MB,
        large_file_policy="allow",
    )
    assert allowed.capacity_tier == "normal"

    # 5. Hard limit exceeded (> 200 MB source or > 20,000 chapters or memory budget) always blocks
    with pytest.raises(CapacityBlockedError):
        evaluate_capacity(total_source_bytes=210 * BYTES_PER_MB, large_file_policy="allow")

    with pytest.raises(CapacityBlockedError):
        evaluate_capacity(
            total_source_bytes=1 * BYTES_PER_MB,
            total_chapters=20_001,
        )

    with pytest.raises(CapacityBlockedError):
        evaluate_capacity(
            total_source_bytes=1 * BYTES_PER_MB,
            memory_limit_mb=512,
            observed_rss_mb=600.0,
        )


def test_storage_layout_partitioning_and_stdlib_memory_sampling() -> None:
    assert (
        decide_storage_layout(preference="auto", has_volumes=True, total_chapters=50)
        == "volume_partitioned"
    )
    assert (
        decide_storage_layout(
            preference="auto",
            has_volumes=False,
            total_chapters=1_500,
            bucket_partition_threshold=1_000,
        )
        == "bucket_partitioned"
    )
    assert (
        decide_storage_layout(preference="flat", has_volumes=True, total_chapters=5_000) == "flat"
    )

    was_tracing = tracemalloc.is_tracing()
    if not was_tracing:
        tracemalloc.start()
    try:
        rss_mb, traced_mb = sample_memory_usage_mb()
        assert traced_mb is not None
        assert traced_mb >= 0.0
        if rss_mb is not None:
            assert rss_mb > 0.0
    finally:
        if not was_tracing:
            tracemalloc.stop()

"""Unit tests for dynamic character-count chapter-atomic batch planning."""

from __future__ import annotations

from dataclasses import fields

import pytest

from aj_novel_importer.analysis.batching import (
    BatchableChapterUnit,
    PlannedBatch,
    plan_chapter_batches,
)
from aj_novel_importer.analysis.fingerprint import sha256_utf8
from aj_novel_importer.exceptions import UsageOrConfigError


def _unit(seq: int, chars: int) -> BatchableChapterUnit:
    return BatchableChapterUnit(
        chapter_id=f"ch_{seq:04d}",
        seq_index=seq,
        raw_char_count=chars,
        cjk_char_count=int(chars * 0.9),
        normalized_sha256=sha256_utf8(f"chapter-{seq}-{chars}"),
    )


def test_two_25000_char_chapters_split_into_separate_batches_under_30000_target() -> None:
    """Required scenario: 25,000-char chapters must never merge into 50,000 chars."""
    units = [_unit(1, 25_000), _unit(2, 25_000)]
    batches = plan_chapter_batches(units, target_batch_chars=30_000)

    assert len(batches) == 2
    assert batches[0].chapter_ids == ("ch_0001",)
    assert batches[0].total_raw_chars == 25_000
    assert batches[0].is_oversized_single_chapter is False

    assert batches[1].chapter_ids == ("ch_0002",)
    assert batches[1].total_raw_chars == 25_000
    assert batches[1].is_oversized_single_chapter is False


def test_oversized_single_chapter_isolated_and_zero_body_duplication() -> None:
    units = [
        _unit(1, 12_000),
        _unit(2, 15_000),
        _unit(3, 45_000),  # Oversized single chapter
        _unit(4, 10_000),
    ]
    batches = plan_chapter_batches(units, target_batch_chars=30_000)

    assert len(batches) == 3
    assert batches[0].chapter_ids == ("ch_0001", "ch_0002")
    assert batches[0].total_raw_chars == 27_000
    assert batches[0].is_oversized_single_chapter is False

    assert batches[1].chapter_ids == ("ch_0003",)
    assert batches[1].total_raw_chars == 45_000
    assert batches[1].is_oversized_single_chapter is True

    assert batches[2].chapter_ids == ("ch_0004",)
    assert batches[2].total_raw_chars == 10_000

    # Ensure PlannedBatch schema holds zero text/body fields
    field_names = {f.name for f in fields(PlannedBatch)}
    assert "text" not in field_names
    assert "body" not in field_names
    assert "content" not in field_names


def test_rejects_non_monotonic_seq_index_or_invalid_target() -> None:
    with pytest.raises(UsageOrConfigError):
        plan_chapter_batches([_unit(2, 1000), _unit(1, 1000)], target_batch_chars=30_000)

    with pytest.raises(UsageOrConfigError):
        plan_chapter_batches([_unit(1, 1000)], target_batch_chars=0)

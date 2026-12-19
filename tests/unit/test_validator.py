"""Unit tests for Segment Ownership Ledger dual conservation validation."""

from __future__ import annotations

import pytest

from aj_novel_importer.analysis.fingerprint import sha256_utf8
from aj_novel_importer.analysis.validator import (
    LedgerSegmentEntry,
    verify_segment_ownership_ledger,
)
from aj_novel_importer.exceptions import EXIT_INTEGRITY_FAILED, IntegrityFailedError


def test_ledger_passes_on_exact_partition_and_matching_non_ws_hash() -> None:
    digest = sha256_utf8("visiblecontent")
    segments = [
        LedgerSegmentEntry("seg_0", "front_matter", "ch_0000_front_matter", 1, 2, 0, 20, 4),
        LedgerSegmentEntry("seg_1", "volume_header", "vol_1", 3, 4, 20, 45, 5),
        LedgerSegmentEntry("seg_2", "chapter_body", "ch_0001", 5, 20, 45, 150, 50),
    ]
    res = verify_segment_ownership_ledger(
        expected_total_bytes=150,
        claimed_segments=segments,
        source_non_ws_sha256=digest,
        exported_non_ws_sha256=digest,
    )
    assert res.byte_coverage_complete is True
    assert res.unassigned_gap_bytes == 0
    assert res.total_accounted_bytes == 150
    assert res.content_conservation_verified is True


def test_ledger_detects_single_byte_unassigned_gap_and_raises_exit_5() -> None:
    digest = sha256_utf8("visible")
    # Byte 20 is silently skipped between [0, 20) and [21, 100)
    segments = [
        LedgerSegmentEntry("seg_0", "front_matter", "ch_0000_front_matter", 1, 2, 0, 20, 4),
        LedgerSegmentEntry("seg_1", "chapter_body", "ch_0001", 3, 10, 21, 100, 30),
    ]
    with pytest.raises(IntegrityFailedError) as exc_info:
        verify_segment_ownership_ledger(
            expected_total_bytes=100,
            claimed_segments=segments,
            source_non_ws_sha256=digest,
            exported_non_ws_sha256=digest,
        )
    assert exc_info.value.exit_code == EXIT_INTEGRITY_FAILED

    non_raising = verify_segment_ownership_ledger(
        expected_total_bytes=100,
        claimed_segments=segments,
        source_non_ws_sha256=digest,
        exported_non_ws_sha256=digest,
        raise_on_failure=False,
    )
    assert non_raising.unassigned_gap_bytes == 1
    assert any(e.owner_kind == "unassigned_gap" for e in non_raising.entries)


def test_ledger_rejects_overlapping_ranges_and_non_ws_hash_mismatch() -> None:
    d1 = sha256_utf8("abc")
    d2 = sha256_utf8("abd")

    with pytest.raises(IntegrityFailedError):
        verify_segment_ownership_ledger(
            expected_total_bytes=100,
            claimed_segments=[
                LedgerSegmentEntry("s1", "chapter_body", "ch_0001", 1, 5, 0, 60, 10),
                LedgerSegmentEntry("s2", "chapter_body", "ch_0002", 6, 10, 55, 100, 10),
            ],
            source_non_ws_sha256=d1,
            exported_non_ws_sha256=d1,
        )

    with pytest.raises(IntegrityFailedError):
        verify_segment_ownership_ledger(
            expected_total_bytes=100,
            claimed_segments=[
                LedgerSegmentEntry("s1", "chapter_body", "ch_0001", 1, 10, 0, 100, 10),
            ],
            source_non_ws_sha256=d1,
            exported_non_ws_sha256=d2,
        )

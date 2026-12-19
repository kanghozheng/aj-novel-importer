"""Segment Ownership Ledger and dual conservation verification (stdlib-only)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from aj_novel_importer.exceptions import IntegrityFailedError

LedgerOwnerKind = Literal[
    "front_matter",
    "volume_header",
    "chapter_body",
    "unassigned_gap",
]


@dataclass(frozen=True, slots=True)
class LedgerSegmentEntry:
    """A single contiguous byte/line ownership entry in the source file ledger."""

    segment_id: str
    owner_kind: LedgerOwnerKind
    owner_id: str | None
    line_start: int
    line_end: int
    byte_start: int
    byte_end: int
    non_ws_char_count: int


@dataclass(frozen=True, slots=True)
class LedgerVerificationResult:
    """Outcome of dual conservation audit (physical byte coverage + visible char stream hash)."""

    entries: tuple[LedgerSegmentEntry, ...]
    byte_coverage_complete: bool
    total_accounted_bytes: int
    unassigned_gap_bytes: int
    front_matter_bytes: int
    volume_header_bytes: int
    chapter_body_bytes: int
    source_non_ws_sha256: str
    exported_non_ws_sha256: str
    content_conservation_verified: bool


def verify_segment_ownership_ledger(
    *,
    expected_total_bytes: int,
    claimed_segments: Sequence[LedgerSegmentEntry],
    source_non_ws_sha256: str,
    exported_non_ws_sha256: str,
    raise_on_failure: bool = True,
) -> LedgerVerificationResult:
    """Audit ``[0, expected_total_bytes)`` byte coverage and non-whitespace conservation."""
    if expected_total_bytes < 0:
        raise IntegrityFailedError(f"Invalid expected_total_bytes: {expected_total_bytes}")

    ordered = sorted(claimed_segments, key=lambda item: (item.byte_start, item.byte_end))
    full_ledger: list[LedgerSegmentEntry] = []

    cursor = 0
    gap_counter = 0
    front_bytes = 0
    vol_bytes = 0
    chap_bytes = 0
    gap_bytes = 0

    for seg in ordered:
        if seg.byte_start < 0 or seg.byte_end < seg.byte_start:
            raise IntegrityFailedError(
                f"Malformed segment range [{seg.byte_start}, {seg.byte_end}) in {seg.segment_id}.",
                error_code="LEDGER_MALFORMED_RANGE",
            )
        if seg.byte_end > expected_total_bytes:
            raise IntegrityFailedError(
                f"Segment {seg.segment_id} end ({seg.byte_end}) > total ({expected_total_bytes}).",
                error_code="LEDGER_OUT_OF_BOUNDS",
            )
        if seg.byte_start < cursor:
            raise IntegrityFailedError(
                f"Overlapping byte segments detected at offset {seg.byte_start} (cursor={cursor}) "
                f"in {seg.segment_id}.",
                error_code="LEDGER_OVERLAPPING_SEGMENTS",
            )

        if seg.byte_start > cursor:
            gap_counter += 1
            delta = seg.byte_start - cursor
            gap_bytes += delta
            full_ledger.append(
                LedgerSegmentEntry(
                    segment_id=f"gap_{gap_counter:04d}",
                    owner_kind="unassigned_gap",
                    owner_id=None,
                    line_start=max(1, seg.line_start),
                    line_end=max(1, seg.line_start),
                    byte_start=cursor,
                    byte_end=seg.byte_start,
                    non_ws_char_count=0,
                )
            )

        span = seg.byte_end - seg.byte_start
        if seg.owner_kind == "front_matter":
            front_bytes += span
        elif seg.owner_kind == "volume_header":
            vol_bytes += span
        elif seg.owner_kind == "chapter_body":
            chap_bytes += span
        else:
            gap_bytes += span

        full_ledger.append(seg)
        cursor = seg.byte_end

    if cursor < expected_total_bytes:
        gap_counter += 1
        delta = expected_total_bytes - cursor
        gap_bytes += delta
        last_line = full_ledger[-1].line_end if full_ledger else 1
        full_ledger.append(
            LedgerSegmentEntry(
                segment_id=f"gap_{gap_counter:04d}",
                owner_kind="unassigned_gap",
                owner_id=None,
                line_start=last_line,
                line_end=last_line,
                byte_start=cursor,
                byte_end=expected_total_bytes,
                non_ws_char_count=0,
            )
        )

    accounted_bytes = front_bytes + vol_bytes + chap_bytes
    byte_complete = gap_bytes == 0 and accounted_bytes == expected_total_bytes
    hash_conserved = source_non_ws_sha256 == exported_non_ws_sha256

    result = LedgerVerificationResult(
        entries=tuple(full_ledger),
        byte_coverage_complete=byte_complete,
        total_accounted_bytes=accounted_bytes,
        unassigned_gap_bytes=gap_bytes,
        front_matter_bytes=front_bytes,
        volume_header_bytes=vol_bytes,
        chapter_body_bytes=chap_bytes,
        source_non_ws_sha256=source_non_ws_sha256,
        exported_non_ws_sha256=exported_non_ws_sha256,
        content_conservation_verified=hash_conserved,
    )

    if raise_on_failure and (not byte_complete or not hash_conserved):
        reasons: list[str] = []
        if not byte_complete:
            reasons.append(
                f"unassigned_gap_bytes={gap_bytes} "
                f"(accounted={accounted_bytes}/{expected_total_bytes})"
            )
        if not hash_conserved:
            reasons.append(
                f"non-whitespace SHA-256 mismatch (source={source_non_ws_sha256[:12]}.. "
                f"!= exported={exported_non_ws_sha256[:12]}..)"
            )
        raise IntegrityFailedError(
            "Segment ownership ledger conservation failed: " + "; ".join(reasons),
            error_code="LEDGER_CONSERVATION_FAILED",
            details={
                "unassigned_gap_bytes": gap_bytes,
                "total_accounted_bytes": accounted_bytes,
                "expected_total_bytes": expected_total_bytes,
                "source_non_ws_sha256": source_non_ws_sha256,
                "exported_non_ws_sha256": exported_non_ws_sha256,
            },
        )

    return result


__all__ = [
    "LedgerOwnerKind",
    "LedgerSegmentEntry",
    "LedgerVerificationResult",
    "verify_segment_ownership_ledger",
]

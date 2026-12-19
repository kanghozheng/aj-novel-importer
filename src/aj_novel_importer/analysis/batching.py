"""Chapter-atomic greedy dynamic character batching planner (stdlib-only)."""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass

from aj_novel_importer.analysis.fingerprint import compute_batch_fingerprint
from aj_novel_importer.exceptions import UsageOrConfigError


@dataclass(frozen=True, slots=True)
class BatchableChapterUnit:
    """Lightweight chapter sizing descriptor consumed by the batch planner (zero body text)."""

    chapter_id: str
    seq_index: int
    raw_char_count: int
    cjk_char_count: int
    normalized_sha256: str


@dataclass(frozen=True, slots=True)
class PlannedBatch:
    """Planned downstream processing batch without duplicating chapter body text."""

    batch_id: str
    target_batch_chars: int
    seq_start: int
    seq_end: int
    chapter_ids: tuple[str, ...]
    chapter_count: int
    total_raw_chars: int
    total_cjk_chars: int
    is_oversized_single_chapter: bool
    batch_fingerprint: str


def plan_chapter_batches(
    units: Sequence[BatchableChapterUnit],
    *,
    target_batch_chars: int = 30_000,
) -> tuple[PlannedBatch, ...]:
    """Pack ordered chapters into chapter-atomic batches bounded by ``target_batch_chars``.

    Invariants:
    1. Chapters are never split across batches.
    2. Multi-chapter batches strictly satisfy ``total_raw_chars <= target_batch_chars``.
    3. Any single chapter with ``raw_char_count > target_batch_chars`` forms its own
       isolated batch with ``is_oversized_single_chapter=True``.
    4. No chapter body text is stored inside ``PlannedBatch``.
    """
    if target_batch_chars <= 0:
        raise UsageOrConfigError("target_batch_chars must be > 0.")
    if not units:
        return ()

    for prev, curr in itertools.pairwise(units):
        if curr.seq_index <= prev.seq_index:
            raise UsageOrConfigError(
                f"BatchableChapterUnit sequence must be strictly ascending by seq_index "
                f"(saw {prev.seq_index} then {curr.seq_index})."
            )
    for unit in units:
        if unit.raw_char_count < 0 or unit.cjk_char_count < 0:
            raise UsageOrConfigError(f"Negative character count in {unit.chapter_id}.")

    grouped: list[tuple[list[BatchableChapterUnit], bool]] = []
    current_bucket: list[BatchableChapterUnit] = []
    current_chars = 0

    for unit in units:
        if unit.raw_char_count > target_batch_chars:
            if current_bucket:
                grouped.append((current_bucket, False))
                current_bucket = []
                current_chars = 0
            grouped.append(([unit], True))
            continue

        if current_bucket and (current_chars + unit.raw_char_count > target_batch_chars):
            grouped.append((current_bucket, False))
            current_bucket = [unit]
            current_chars = unit.raw_char_count
        else:
            current_bucket.append(unit)
            current_chars += unit.raw_char_count

    if current_bucket:
        grouped.append((current_bucket, False))

    pad = max(4, len(str(len(grouped))))
    batches: list[PlannedBatch] = []
    for idx, (bucket, is_oversized) in enumerate(grouped, start=1):
        ch_ids = tuple(item.chapter_id for item in bucket)
        hashes = [item.normalized_sha256 for item in bucket]
        batches.append(
            PlannedBatch(
                batch_id=f"batch_{idx:0{pad}d}",
                target_batch_chars=target_batch_chars,
                seq_start=bucket[0].seq_index,
                seq_end=bucket[-1].seq_index,
                chapter_ids=ch_ids,
                chapter_count=len(bucket),
                total_raw_chars=sum(item.raw_char_count for item in bucket),
                total_cjk_chars=sum(item.cjk_char_count for item in bucket),
                is_oversized_single_chapter=is_oversized,
                batch_fingerprint=compute_batch_fingerprint(hashes),
            )
        )

    return tuple(batches)


__all__ = [
    "BatchableChapterUnit",
    "PlannedBatch",
    "plan_chapter_batches",
]

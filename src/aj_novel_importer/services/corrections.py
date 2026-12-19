"""Manual CorrectionConfig loader, dual-anchor verification, and split plan rewriter."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

import yaml
from pydantic import ValidationError

from aj_novel_importer.contracts import CorrectionConfig
from aj_novel_importer.core.numbering import parse_chapter_number
from aj_novel_importer.core.splitter import (
    HeadingKind,
    RawSegmentPlan,
    SegmentOwnerKind,
    SplitPlanResult,
    SuspectedHeadingItem,
)
from aj_novel_importer.exceptions import UsageOrConfigError

_HEADING_TOKEN_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[\s：:、._—\-]+")


@dataclass(frozen=True, slots=True)
class LineAnchorSnapshot:
    """Lightweight O(1) snapshot of a specific source line referenced by CorrectionConfig."""

    line_no: int
    byte_start: int
    byte_end: int
    raw_text: str
    non_ws_before: int
    non_ws_after: int


@dataclass(frozen=True, slots=True)
class CorrectedSegmentPlan:
    """Segment plan enriched with applied manual correction rule IDs."""

    owner_kind: SegmentOwnerKind
    section_kind: Literal["front_matter", "chapter", "special"] | None
    line_start: int
    line_end: int
    byte_start: int
    byte_end: int
    non_ws_char_count: int
    volume_index: int | None
    raw_volume_label: str | None
    raw_chapter_no: str | None
    parsed_chapter_num: int | None
    raw_title: str
    clean_title: str
    heading_confidence: float
    applied_correction_ids: tuple[str, ...] = ()


@dataclass(slots=True)
class _EditableBoundary:
    line_no: int
    byte_start: int
    non_ws_before: int
    kind: HeadingKind
    raw_chapter_no: str | None
    parsed_chapter_num: int | None
    raw_title: str
    clean_title: str
    heading_confidence: float
    override_volume_index: int | None
    override_volume_label: str | None
    applied_ids: list[str]


def wrap_unmodified_segments(
    segments: Sequence[RawSegmentPlan],
) -> tuple[CorrectedSegmentPlan, ...]:
    """Lift Pass 1 ``RawSegmentPlan`` items into ``CorrectedSegmentPlan`` without changes."""
    return tuple(
        CorrectedSegmentPlan(
            owner_kind=s.owner_kind,
            section_kind=s.section_kind,
            line_start=s.line_start,
            line_end=s.line_end,
            byte_start=s.byte_start,
            byte_end=s.byte_end,
            non_ws_char_count=s.non_ws_char_count,
            volume_index=s.volume_index,
            raw_volume_label=s.raw_volume_label,
            raw_chapter_no=s.raw_chapter_no,
            parsed_chapter_num=s.parsed_chapter_num,
            raw_title=s.raw_title,
            clean_title=s.clean_title,
            heading_confidence=s.heading_confidence,
            applied_correction_ids=(),
        )
        for s in segments
    )


def load_correction_config(path: Path) -> CorrectionConfig:
    """Load and validate a JSON or YAML ``CorrectionConfig`` file."""
    if not path.exists() or not path.is_file():
        raise UsageOrConfigError(f"Corrections file does not exist: {path}")

    ext = path.suffix.lower()
    if ext not in (".json", ".yaml", ".yml"):
        raise UsageOrConfigError(
            f"Unsupported corrections file format '{ext}'; expected .json, .yaml, or .yml."
        )

    try:
        raw_content = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UsageOrConfigError(f"Corrections file '{path}' must be valid UTF-8: {exc}") from exc

    try:
        parsed_data = json.loads(raw_content) if ext == ".json" else yaml.safe_load(raw_content)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise UsageOrConfigError(f"Failed to parse corrections file '{path}': {exc}") from exc

    if not isinstance(parsed_data, dict):
        raise UsageOrConfigError(f"Corrections file '{path}' root must be a JSON/YAML object.")

    try:
        return CorrectionConfig.model_validate(parsed_data)
    except ValidationError as exc:
        raise UsageOrConfigError(
            f"Invalid CorrectionConfig schema in '{path.name}': {exc}"
        ) from exc


def collect_referenced_line_numbers(config: CorrectionConfig) -> frozenset[int]:
    """Return all 1-based line numbers referenced across ``CorrectionConfig`` rules."""
    lines: set[int] = set()
    for r_force in config.force_headings:
        lines.add(r_force.line_no)
    for r_excl in config.exclude_headings:
        lines.add(r_excl.line_no)
    for r_merge in config.merge_chapters:
        lines.add(r_merge.from_heading_line_no)
        lines.add(r_merge.into_previous_heading_line_no)
    for r_split in config.split_chapters:
        lines.add(r_split.insert_before_line_no)
    for r_meta in config.metadata_overrides:
        lines.add(r_meta.heading_line_no)
    return frozenset(lines)


def _extract_token_and_title_from_line(
    raw_text: str,
    kind: HeadingKind,
    override_title: str | None,
) -> tuple[str | None, int | None, str, str]:
    stripped = raw_text.strip() or (override_title or "untitled")
    parts = _HEADING_TOKEN_SPLIT_RE.split(stripped, maxsplit=1)
    first_tok = parts[0].strip() if parts else stripped
    parsed_num = parse_chapter_number(first_tok) if kind != "special" else None

    if parsed_num is not None or kind == "special":
        raw_no: str | None = first_tok
        default_clean = parts[1].strip() if len(parts) > 1 and parts[1].strip() else stripped
    else:
        raw_no = None
        default_clean = stripped

    clean_title = (
        override_title.strip() if override_title and override_title.strip() else default_clean
    )
    return (raw_no, parsed_num, stripped, clean_title)


def _require_verified_snapshot(
    line_no: int,
    expected_snippet: str,
    rule_id: str,
    line_snapshots: Mapping[int, LineAnchorSnapshot],
    total_lines: int,
) -> LineAnchorSnapshot:
    if line_no > total_lines or line_no not in line_snapshots:
        raise UsageOrConfigError(
            f"Correction rule '{rule_id}' references out-of-range line {line_no} "
            f"(file has {total_lines} lines).",
            error_code="CORRECTION_LINE_OUT_OF_RANGE",
        )
    snap = line_snapshots[line_no]
    if expected_snippet not in snap.raw_text:
        raise UsageOrConfigError(
            f"Correction rule '{rule_id}' snippet mismatch at line {line_no}: "
            f"expected {expected_snippet!r} inside {snap.raw_text!r}.",
            error_code="CORRECTION_SNIPPET_MISMATCH",
        )
    return snap


def apply_corrections_to_split_plan(
    plan: SplitPlanResult,
    config: CorrectionConfig,
    *,
    actual_source_sha256: str,
    line_snapshots: Mapping[int, LineAnchorSnapshot],
) -> tuple[tuple[CorrectedSegmentPlan, ...], tuple[SuspectedHeadingItem, ...]]:
    """Apply verified manual corrections while preserving 100% byte & content conservation."""
    if config.target_source_sha256 != actual_source_sha256:
        raise UsageOrConfigError(
            f"CorrectionConfig target_source_sha256 ({config.target_source_sha256[:12]}..) "
            f"does not match source file SHA-256 ({actual_source_sha256[:12]}..).",
            error_code="CORRECTION_SOURCE_HASH_MISMATCH",
        )

    if plan.total_bytes == 0:
        raise UsageOrConfigError("Cannot apply line corrections to an empty 0-byte source file.")

    # Track cumulative non_ws_before for every existing segment start
    boundaries: dict[int, _EditableBoundary] = {}
    running_non_ws = 0
    for seg in plan.segments:
        seg_non_ws_before = running_non_ws
        running_non_ws += seg.non_ws_char_count
        if seg.owner_kind == "front_matter":
            continue
        b_kind: HeadingKind = (
            "volume"
            if seg.owner_kind == "volume_header"
            else ("special" if seg.section_kind == "special" else "chapter")
        )
        boundaries[seg.line_start] = _EditableBoundary(
            line_no=seg.line_start,
            byte_start=seg.byte_start,
            non_ws_before=seg_non_ws_before,
            kind=b_kind,
            raw_chapter_no=seg.raw_chapter_no,
            parsed_chapter_num=seg.parsed_chapter_num,
            raw_title=seg.raw_title,
            clean_title=seg.clean_title,
            heading_confidence=seg.heading_confidence,
            override_volume_index=None,
            override_volume_label=None,
            applied_ids=[],
        )

    handled_suspected_lines: set[int] = set()

    # 1. Exclude false-positive headings
    for excl in config.exclude_headings:
        _require_verified_snapshot(
            excl.line_no,
            excl.expected_line_snippet,
            excl.rule_id,
            line_snapshots,
            plan.total_lines,
        )
        boundaries.pop(excl.line_no, None)
        handled_suspected_lines.add(excl.line_no)

    # 2. Force missed headings
    for frc in config.force_headings:
        snap = _require_verified_snapshot(
            frc.line_no,
            frc.expected_line_snippet,
            frc.rule_id,
            line_snapshots,
            plan.total_lines,
        )
        raw_no, parsed_num, raw_t, clean_t = _extract_token_and_title_from_line(
            snap.raw_text, frc.kind, frc.override_title
        )
        existing = boundaries.get(frc.line_no)
        prev_ids = list(existing.applied_ids) if existing is not None else []
        prev_ids.append(frc.rule_id)
        boundaries[frc.line_no] = _EditableBoundary(
            line_no=frc.line_no,
            byte_start=snap.byte_start,
            non_ws_before=snap.non_ws_before,
            kind=frc.kind,
            raw_chapter_no=raw_no,
            parsed_chapter_num=parsed_num,
            raw_title=raw_t,
            clean_title=clean_t,
            heading_confidence=1.0,
            override_volume_index=None,
            override_volume_label=None,
            applied_ids=prev_ids,
        )
        handled_suspected_lines.add(frc.line_no)

    # 3. Synthetic splits (metadata-only title; raw file bytes remain untouched)
    for spl in config.split_chapters:
        snap = _require_verified_snapshot(
            spl.insert_before_line_no,
            spl.expected_line_snippet,
            spl.rule_id,
            line_snapshots,
            plan.total_lines,
        )
        if spl.insert_before_line_no in boundaries:
            raise UsageOrConfigError(
                f"Split rule '{spl.rule_id}' line {spl.insert_before_line_no} is already a heading."
            )
        syn_title = spl.synthetic_title.strip()
        boundaries[spl.insert_before_line_no] = _EditableBoundary(
            line_no=spl.insert_before_line_no,
            byte_start=snap.byte_start,
            non_ws_before=snap.non_ws_before,
            kind="chapter",
            raw_chapter_no=None,
            parsed_chapter_num=None,
            raw_title=syn_title,
            clean_title=syn_title,
            heading_confidence=1.0,
            override_volume_index=None,
            override_volume_label=None,
            applied_ids=[spl.rule_id],
        )

    # 4. Merge chapters (process descending so chained merges fold cleanly)
    for mrg in sorted(
        config.merge_chapters,
        key=lambda item: item.from_heading_line_no,
        reverse=True,
    ):
        if mrg.into_previous_heading_line_no not in boundaries:
            raise UsageOrConfigError(
                f"Merge rule '{mrg.rule_id}' target heading line "
                f"{mrg.into_previous_heading_line_no} is not an active heading."
            )
        if mrg.from_heading_line_no not in boundaries:
            raise UsageOrConfigError(
                f"Merge rule '{mrg.rule_id}' source heading line "
                f"{mrg.from_heading_line_no} is not an active heading."
            )
        intervening = [
            ln
            for ln in boundaries
            if mrg.into_previous_heading_line_no < ln <= mrg.from_heading_line_no
        ]
        for ln in intervening:
            del boundaries[ln]
        boundaries[mrg.into_previous_heading_line_no].applied_ids.append(mrg.rule_id)

    # 5. Metadata overrides
    for ovr in config.metadata_overrides:
        if ovr.heading_line_no not in boundaries:
            raise UsageOrConfigError(
                f"Metadata override '{ovr.rule_id}' line {ovr.heading_line_no} "
                "is not an active heading."
            )
        target_b = boundaries[ovr.heading_line_no]
        if ovr.volume_index is not None:
            target_b.override_volume_index = ovr.volume_index
        if ovr.raw_volume_label is not None:
            target_b.override_volume_label = ovr.raw_volume_label
        if ovr.raw_chapter_no is not None:
            target_b.raw_chapter_no = ovr.raw_chapter_no
            target_b.parsed_chapter_num = parse_chapter_number(ovr.raw_chapter_no)
        if ovr.clean_title is not None and ovr.clean_title.strip():
            target_b.clean_title = ovr.clean_title.strip()
        target_b.applied_ids.append(ovr.rule_id)

    remaining_suspected = tuple(
        item
        for item in plan.low_confidence_candidates
        if item.line_no not in handled_suspected_lines
    )

    ordered_b = sorted(boundaries.values(), key=lambda b: (b.byte_start, b.line_no))
    if not ordered_b:
        return (
            (
                CorrectedSegmentPlan(
                    owner_kind="front_matter",
                    section_kind="front_matter",
                    line_start=1,
                    line_end=plan.total_lines,
                    byte_start=0,
                    byte_end=plan.total_bytes,
                    non_ws_char_count=plan.total_non_ws_chars,
                    volume_index=None,
                    raw_volume_label=None,
                    raw_chapter_no=None,
                    parsed_chapter_num=None,
                    raw_title="front_matter",
                    clean_title="front_matter",
                    heading_confidence=1.0,
                    applied_correction_ids=(),
                ),
            ),
            remaining_suspected,
        )

    out_segments: list[CorrectedSegmentPlan] = []
    first_b = ordered_b[0]
    if first_b.byte_start > 0:
        out_segments.append(
            CorrectedSegmentPlan(
                owner_kind="front_matter",
                section_kind="front_matter",
                line_start=1,
                line_end=max(1, first_b.line_no - 1),
                byte_start=0,
                byte_end=first_b.byte_start,
                non_ws_char_count=first_b.non_ws_before,
                volume_index=None,
                raw_volume_label=None,
                raw_chapter_no=None,
                parsed_chapter_num=None,
                raw_title="front_matter",
                clean_title="front_matter",
                heading_confidence=1.0,
                applied_correction_ids=(),
            )
        )

    curr_vol_idx: int | None = None
    curr_vol_label: str | None = None

    for idx, bnd in enumerate(ordered_b):
        next_byte = ordered_b[idx + 1].byte_start if idx + 1 < len(ordered_b) else plan.total_bytes
        next_line_end = (
            max(bnd.line_no, ordered_b[idx + 1].line_no - 1)
            if idx + 1 < len(ordered_b)
            else plan.total_lines
        )
        next_non_ws = (
            ordered_b[idx + 1].non_ws_before
            if idx + 1 < len(ordered_b)
            else plan.total_non_ws_chars
        )
        seg_non_ws = max(0, next_non_ws - bnd.non_ws_before)

        if bnd.kind == "volume":
            curr_vol_idx = (
                bnd.override_volume_index
                if bnd.override_volume_index is not None
                else (1 if curr_vol_idx is None else curr_vol_idx + 1)
            )
            curr_vol_label = (
                bnd.override_volume_label
                if bnd.override_volume_label is not None
                else bnd.raw_title
            )
            out_segments.append(
                CorrectedSegmentPlan(
                    owner_kind="volume_header",
                    section_kind=None,
                    line_start=bnd.line_no,
                    line_end=next_line_end,
                    byte_start=bnd.byte_start,
                    byte_end=next_byte,
                    non_ws_char_count=seg_non_ws,
                    volume_index=curr_vol_idx,
                    raw_volume_label=curr_vol_label,
                    raw_chapter_no=bnd.raw_chapter_no,
                    parsed_chapter_num=bnd.parsed_chapter_num,
                    raw_title=bnd.raw_title,
                    clean_title=bnd.clean_title or bnd.raw_title,
                    heading_confidence=bnd.heading_confidence,
                    applied_correction_ids=tuple(bnd.applied_ids),
                )
            )
        else:
            eff_vol_idx = (
                bnd.override_volume_index if bnd.override_volume_index is not None else curr_vol_idx
            )
            eff_vol_label = (
                bnd.override_volume_label
                if bnd.override_volume_label is not None
                else curr_vol_label
            )
            sec_kind: Literal["chapter", "special"] = (
                "special" if bnd.kind == "special" else "chapter"
            )
            out_segments.append(
                CorrectedSegmentPlan(
                    owner_kind="chapter_body",
                    section_kind=sec_kind,
                    line_start=bnd.line_no,
                    line_end=next_line_end,
                    byte_start=bnd.byte_start,
                    byte_end=next_byte,
                    non_ws_char_count=seg_non_ws,
                    volume_index=eff_vol_idx,
                    raw_volume_label=eff_vol_label,
                    raw_chapter_no=bnd.raw_chapter_no,
                    parsed_chapter_num=bnd.parsed_chapter_num,
                    raw_title=bnd.raw_title,
                    clean_title=bnd.clean_title or bnd.raw_title,
                    heading_confidence=bnd.heading_confidence,
                    applied_correction_ids=tuple(bnd.applied_ids),
                )
            )

    return (tuple(out_segments), remaining_suspected)


__all__ = [
    "CorrectedSegmentPlan",
    "LineAnchorSnapshot",
    "apply_corrections_to_split_plan",
    "collect_referenced_line_numbers",
    "load_correction_config",
    "wrap_unmodified_segments",
]

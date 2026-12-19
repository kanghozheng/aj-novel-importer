"""Integrity report, manual CorrectionConfig, and IncrementalDiffReport contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from aj_novel_importer.contracts.chapter import Sha256Hex, StrictContractModel


class DiagnosticIssue(StrictContractModel):
    """Structured diagnostic message emitted during import or offline checks."""

    code: str = Field(min_length=1)
    severity: Literal["info", "warning", "error"]
    message: str = Field(min_length=1)
    line_no: int | None = Field(default=None, ge=1)
    byte_offset: int | None = Field(default=None, ge=0)


class SegmentIntegrityReport(StrictContractModel):
    """Segment Ownership Ledger audit summary proving zero silent text loss."""

    byte_coverage_complete: bool
    total_accounted_bytes: int = Field(ge=0)
    unassigned_gap_bytes: int = Field(ge=0)
    front_matter_bytes: int = Field(ge=0)
    volume_header_bytes: int = Field(ge=0)
    chapter_body_bytes: int = Field(ge=0)
    source_non_ws_sha256: Sha256Hex
    exported_non_ws_sha256: Sha256Hex
    content_conservation_verified: bool

    @model_validator(mode="after")
    def validate_accounting_identity(self) -> SegmentIntegrityReport:
        partition_sum = self.front_matter_bytes + self.volume_header_bytes + self.chapter_body_bytes
        if self.total_accounted_bytes != partition_sum:
            raise ValueError(
                f"total_accounted_bytes ({self.total_accounted_bytes}) must equal sum of "
                f"front_matter + volume_header + chapter_body bytes ({partition_sum})."
            )
        expected_conservation = self.source_non_ws_sha256 == self.exported_non_ws_sha256
        if self.content_conservation_verified != expected_conservation:
            raise ValueError(
                "content_conservation_verified must match source/exported non-ws SHA-256 equality."
            )
        if self.unassigned_gap_bytes > 0 and self.byte_coverage_complete:
            raise ValueError("byte_coverage_complete cannot be True when unassigned_gap_bytes > 0.")
        return self


# ── Manual CorrectionConfig Contracts (JSON / YAML) ──────────────────────────


class ForceHeadingRule(StrictContractModel):
    rule_id: str = Field(min_length=1)
    line_no: int = Field(ge=1)
    expected_line_snippet: str = Field(min_length=1)
    kind: Literal["volume", "chapter", "special"] = "chapter"
    override_title: str | None = None


class ExcludeHeadingRule(StrictContractModel):
    rule_id: str = Field(min_length=1)
    line_no: int = Field(ge=1)
    expected_line_snippet: str = Field(min_length=1)
    reason: str | None = None


class MergeChaptersRule(StrictContractModel):
    rule_id: str = Field(min_length=1)
    from_heading_line_no: int = Field(ge=1)
    into_previous_heading_line_no: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_merge_direction(self) -> MergeChaptersRule:
        if self.from_heading_line_no <= self.into_previous_heading_line_no:
            raise ValueError("from_heading_line_no must be > into_previous_heading_line_no.")
        return self


class SplitChapterRule(StrictContractModel):
    rule_id: str = Field(min_length=1)
    insert_before_line_no: int = Field(ge=1)
    expected_line_snippet: str = Field(min_length=1)
    synthetic_title: str = Field(min_length=1)


class MetadataOverrideRule(StrictContractModel):
    rule_id: str = Field(min_length=1)
    heading_line_no: int = Field(ge=1)
    volume_index: int | None = Field(default=None, ge=1)
    raw_volume_label: str | None = None
    raw_chapter_no: str | None = None
    clean_title: str | None = None


class CorrectionConfig(StrictContractModel):
    """Declarative manual correction contract anchored to ``target_source_sha256``."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    target_source_sha256: Sha256Hex
    force_headings: list[ForceHeadingRule] = Field(default_factory=list)
    exclude_headings: list[ExcludeHeadingRule] = Field(default_factory=list)
    merge_chapters: list[MergeChaptersRule] = Field(default_factory=list)
    split_chapters: list[SplitChapterRule] = Field(default_factory=list)
    metadata_overrides: list[MetadataOverrideRule] = Field(default_factory=list)

    @model_validator(mode="after")
    def reject_conflicting_rules(self) -> CorrectionConfig:
        forced_lines = {r.line_no for r in self.force_headings}
        excluded_lines = {r.line_no for r in self.exclude_headings}
        overlap = forced_lines & excluded_lines
        if overlap:
            raise ValueError(
                f"Conflicting CorrectionConfig: lines {sorted(overlap)} appear in both "
                "force_headings and exclude_headings."
            )
        return self


# ── Incremental Re-import Contracts ──────────────────────────────────────────

DiffStatusKind = Literal[
    "unchanged",
    "modified",
    "added",
    "deleted",
    "moved_or_renumbered",
    "ambiguous",
]

MatchTierKind = Literal[
    "exact_hash",
    "title_and_similarity",
    "body_similarity",
    "unmatched",
    "ambiguous_conflict",
]


class CandidateMatchScore(StrictContractModel):
    old_chapter_id: str = Field(pattern=r"^ch_[A-Za-z0-9_]+$")
    similarity_score: float = Field(ge=0.0, le=1.0)
    title_matched: bool
    head_anchor_matched: bool
    tail_anchor_matched: bool


class ChapterDiffEntry(StrictContractModel):
    diff_status: DiffStatusKind
    old_chapter_id: str | None = None
    new_chapter_id: str | None = None
    old_seq_index: int | None = Field(default=None, ge=0)
    new_seq_index: int | None = Field(default=None, ge=0)
    match_tier: MatchTierKind
    similarity_score: float | None = Field(default=None, ge=0.0, le=1.0)
    candidate_matches: list[CandidateMatchScore] = Field(default_factory=list)


class MaterialDiffEntry(StrictContractModel):
    diff_status: Literal["unchanged", "modified", "added", "deleted"]
    material_id: str = Field(pattern=r"^mat_[A-Za-z0-9_]+$")
    original_filename: str = Field(min_length=1)
    old_sha256: Sha256Hex | None = None
    new_sha256: Sha256Hex | None = None


class IncrementalDiffReport(StrictContractModel):
    """Multi-feature incremental diff contract with O(N^2) prefilter threshold metadata.

    Review Revision #4:
    Includes ``fuzzy_pool_prefilter_threshold`` (default 200) so large unmatched pools
    prefilter by title + 200-char head/tail anchors before 3-gram Jaccard scoring.
    """

    schema_version: Literal["1.0.0"] = "1.0.0"
    base_import_id: str = Field(min_length=1)
    base_source_sha256: Sha256Hex | None = None
    new_source_sha256: Sha256Hex | None = None
    fuzzy_pool_prefilter_threshold: int = Field(default=200, ge=1)
    prefilter_applied: bool = False
    has_ambiguous_chapters: bool
    summary_counts: dict[DiffStatusKind, int]
    chapter_diffs: list[ChapterDiffEntry] = Field(default_factory=list)
    material_diffs: list[MaterialDiffEntry] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_ambiguous_flag(self) -> IncrementalDiffReport:
        actual_ambiguous = any(item.diff_status == "ambiguous" for item in self.chapter_diffs)
        if self.has_ambiguous_chapters != actual_ambiguous:
            raise ValueError(
                "has_ambiguous_chapters must match whether any ChapterDiffEntry is 'ambiguous'."
            )
        return self


__all__ = [
    "CandidateMatchScore",
    "ChapterDiffEntry",
    "CorrectionConfig",
    "DiagnosticIssue",
    "DiffStatusKind",
    "ExcludeHeadingRule",
    "ForceHeadingRule",
    "IncrementalDiffReport",
    "MatchTierKind",
    "MaterialDiffEntry",
    "MergeChaptersRule",
    "MetadataOverrideRule",
    "SegmentIntegrityReport",
    "SplitChapterRule",
]

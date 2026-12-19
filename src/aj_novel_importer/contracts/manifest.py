"""Top-level ImportManifest Pydantic v2 contract and cross-entity invariants."""

from __future__ import annotations

import itertools
from datetime import datetime
from typing import Final, Literal

from pydantic import Field, model_validator

from aj_novel_importer.contracts.chapter import (
    BatchPlan,
    ChapterRecord,
    Sha256Hex,
    StrictContractModel,
    SuspectedHeadingCandidate,
)
from aj_novel_importer.contracts.material import MaterialRecord
from aj_novel_importer.contracts.report import DiagnosticIssue, SegmentIntegrityReport

SCHEMA_VERSION: Final[Literal["1.0.0"]] = "1.0.0"

OutlineStatusKind = Literal["complete", "partial", "none", "unknown"]
HandoverModeKind = Literal[
    "align_audit",
    "hybrid_reconstruct_and_align",
    "reverse_archiving",
    "outline_only_bootstrap",
    "confirm_outline_first",
]


class VolumeOutlineCoverage(StrictContractModel):
    """Per-volume author outline availability record for ``partial`` outline mode."""

    volume_index: int = Field(ge=1)
    raw_volume_label: str | None = None
    has_author_outline: bool
    linked_material_ids: list[str] = Field(default_factory=list)
    notes: str | None = None


class OutlineCoverageSpec(StrictContractModel):
    """Zero-LLM handover contract connecting importer evidence to downstream skills."""

    status: OutlineStatusKind
    volume_coverage: list[VolumeOutlineCoverage] = Field(default_factory=list)
    handover_mode: HandoverModeKind
    strict_history_plan_separation: bool = True


class EncodingCandidateScore(StrictContractModel):
    """Serializable encoding confidence evaluation record."""

    encoding: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    strict_decode_passed: bool
    common_cjk_ratio: float = Field(ge=0.0, le=1.0)
    replacement_char_ratio: float = Field(ge=0.0, le=1.0)


class SourceFileMetadata(StrictContractModel):
    """Source text file provenance and encoding confidence metadata."""

    original_filename: str = Field(min_length=1)
    byte_size: int = Field(ge=0)
    source_sha256: Sha256Hex
    detected_bom: str | None = None
    selected_encoding: str = Field(min_length=1)
    encoding_source: Literal["bom", "auto_high_confidence", "user_specified"]
    encoding_confidence: float = Field(ge=0.0, le=1.0)
    encoding_candidates: list[EncodingCandidateScore] = Field(default_factory=list)
    line_endings: dict[Literal["crlf", "lf", "cr"], int]


class CapacityReport(StrictContractModel):
    """Dual byte/character capacity telemetry and physical partitioning decision."""

    total_source_bytes: int = Field(ge=0)
    total_project_bytes: int = Field(ge=0)
    total_raw_chars: int = Field(ge=0)
    total_non_ws_chars: int = Field(ge=0)
    total_cjk_chars: int = Field(ge=0)
    total_chapters: int = Field(ge=0)
    storage_layout: Literal["flat", "volume_partitioned", "bucket_partitioned"]
    capacity_tier: Literal["normal", "soft_warning", "hard_blocked"]
    triggered_thresholds: list[str] = Field(default_factory=list)
    peak_rss_mb: float | None = Field(default=None, ge=0.0)
    peak_tracemalloc_mb: float | None = Field(default=None, ge=0.0)


class ProjectMetadata(StrictContractModel):
    """Project-level profile, exported extension, and three-branch isolation boundaries."""

    project_name: str = Field(min_length=1)
    profile: Literal["aj-novel", "generic"]
    chapter_ext: Literal["md", "txt"]
    immutable_evidence_dirs: list[str]
    derived_workspace_dirs: list[str]
    external_template_applied: bool = False


class ImportManifest(StrictContractModel):
    """Master machine-readable ledger ``import_manifest.json`` for an initialized project."""

    schema_version: Literal["1.0.0"] = SCHEMA_VERSION
    tool_version: str = Field(min_length=1)
    import_id: str = Field(min_length=1)
    generated_at_utc: datetime
    config_fingerprint: Sha256Hex
    project_metadata: ProjectMetadata
    outline_status: OutlineCoverageSpec
    source_metadata: SourceFileMetadata | None = None
    capacity_report: CapacityReport
    integrity_report: SegmentIntegrityReport | None = None
    diagnostics: list[DiagnosticIssue] = Field(default_factory=list)
    low_confidence_candidates: list[SuspectedHeadingCandidate] = Field(default_factory=list)
    chapters: list[ChapterRecord] = Field(default_factory=list)
    materials: list[MaterialRecord] = Field(default_factory=list)
    batch_plans: list[BatchPlan] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_manifest_invariants(self) -> ImportManifest:
        # 1. Unique chapter_ids (decoupled from seq_index values: Review Revision #2)
        chapter_ids = [ch.chapter_id for ch in self.chapters]
        if len(chapter_ids) != len(set(chapter_ids)):
            raise ValueError("Duplicate chapter_id detected in ImportManifest.chapters.")

        # 2. Strictly ascending seq_index and non-overlapping physical byte spans
        seqs = [ch.seq_index for ch in self.chapters]
        if seqs != sorted(set(seqs)):
            raise ValueError("chapters.seq_index must be strictly ascending without duplicates.")

        for prev, curr in itertools.pairwise(self.chapters):
            if prev.byte_end > curr.byte_start:
                raise ValueError(
                    f"Overlapping chapter byte ranges: {prev.chapter_id} "
                    f"[{prev.byte_start}, {prev.byte_end}) overlaps {curr.chapter_id} "
                    f"[{curr.byte_start}, {curr.byte_end})."
                )

        # 3. Unique material_ids
        mat_ids = [m.material_id for m in self.materials]
        if len(mat_ids) != len(set(mat_ids)):
            raise ValueError("Duplicate material_id detected in ImportManifest.materials.")

        # 4. Source file requires a passing zero-gap SegmentIntegrityReport
        if self.source_metadata is not None:
            if self.integrity_report is None:
                raise ValueError("integrity_report is required when source_metadata is present.")
            if self.integrity_report.unassigned_gap_bytes != 0:
                raise ValueError("ImportManifest rejects non-zero unassigned_gap_bytes.")
            if not self.integrity_report.byte_coverage_complete:
                raise ValueError("ImportManifest requires byte_coverage_complete == True.")
            if not self.integrity_report.content_conservation_verified:
                raise ValueError("ImportManifest requires content_conservation_verified == True.")
            if self.integrity_report.total_accounted_bytes != self.source_metadata.byte_size:
                raise ValueError(
                    f"Accounted bytes ({self.integrity_report.total_accounted_bytes}) "
                    f"must equal source byte_size ({self.source_metadata.byte_size})."
                )

        # 5. Batch plans must reference valid, non-duplicated chapter_ids in chapters
        known_id_set = set(chapter_ids)
        seen_batched_ids: set[str] = set()
        for batch in self.batch_plans:
            for cid in batch.chapter_ids:
                if cid not in known_id_set:
                    raise ValueError(
                        f"BatchPlan '{batch.batch_id}' references unknown chapter_id '{cid}'."
                    )
                if cid in seen_batched_ids:
                    raise ValueError(
                        f"chapter_id '{cid}' is assigned to multiple BatchPlan entries."
                    )
                seen_batched_ids.add(cid)

        return self


__all__ = [
    "SCHEMA_VERSION",
    "CapacityReport",
    "EncodingCandidateScore",
    "HandoverModeKind",
    "ImportManifest",
    "OutlineCoverageSpec",
    "OutlineStatusKind",
    "ProjectMetadata",
    "SourceFileMetadata",
    "VolumeOutlineCoverage",
]

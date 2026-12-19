"""Public Pydantic v2 data contracts for aj-novel-importer."""

from __future__ import annotations

from aj_novel_importer.contracts.chapter import (
    BatchPlan,
    ChapterRecord,
    Sha256Hex,
    StrictContractModel,
    SuspectedHeadingCandidate,
)
from aj_novel_importer.contracts.manifest import (
    SCHEMA_VERSION,
    CapacityReport,
    EncodingCandidateScore,
    HandoverModeKind,
    ImportManifest,
    OutlineCoverageSpec,
    OutlineStatusKind,
    ProjectMetadata,
    SourceFileMetadata,
    VolumeOutlineCoverage,
)
from aj_novel_importer.contracts.material import (
    MaterialImportStatusKind,
    MaterialRecord,
    MaterialTypeKind,
)
from aj_novel_importer.contracts.report import (
    CandidateMatchScore,
    ChapterDiffEntry,
    CorrectionConfig,
    DiagnosticIssue,
    DiffStatusKind,
    ExcludeHeadingRule,
    ForceHeadingRule,
    IncrementalDiffReport,
    MatchTierKind,
    MaterialDiffEntry,
    MergeChaptersRule,
    MetadataOverrideRule,
    SegmentIntegrityReport,
    SplitChapterRule,
)

__all__ = [
    "SCHEMA_VERSION",
    "BatchPlan",
    "CandidateMatchScore",
    "CapacityReport",
    "ChapterDiffEntry",
    "ChapterRecord",
    "CorrectionConfig",
    "DiagnosticIssue",
    "DiffStatusKind",
    "EncodingCandidateScore",
    "ExcludeHeadingRule",
    "ForceHeadingRule",
    "HandoverModeKind",
    "ImportManifest",
    "IncrementalDiffReport",
    "MatchTierKind",
    "MaterialDiffEntry",
    "MaterialImportStatusKind",
    "MaterialRecord",
    "MaterialTypeKind",
    "MergeChaptersRule",
    "MetadataOverrideRule",
    "OutlineCoverageSpec",
    "OutlineStatusKind",
    "ProjectMetadata",
    "SegmentIntegrityReport",
    "Sha256Hex",
    "SourceFileMetadata",
    "SplitChapterRule",
    "StrictContractModel",
    "SuspectedHeadingCandidate",
    "VolumeOutlineCoverage",
]

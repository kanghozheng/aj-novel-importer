"""Application orchestration, manual corrections, incremental diff, and atomic recovery."""

from __future__ import annotations

from aj_novel_importer.services.corrections import (
    CorrectedSegmentPlan,
    LineAnchorSnapshot,
    apply_corrections_to_split_plan,
    collect_referenced_line_numbers,
    load_correction_config,
    wrap_unmodified_segments,
)
from aj_novel_importer.services.importer import (
    CheckProjectResult,
    ImportExecutionResult,
    check_project,
    has_actionable_warnings,
    import_project,
    preview_project,
)
from aj_novel_importer.services.incremental import (
    ChapterContentSnapshot,
    compute_incremental_diff,
    load_snapshots_from_project,
)
from aj_novel_importer.services.recovery import (
    DEFAULT_WIN_LOCK_RETRY_DELAYS,
    StagingTransaction,
    check_target_writable,
    inspect_recovery_artifacts,
    rename_directory_with_retry,
)

__all__ = [
    "DEFAULT_WIN_LOCK_RETRY_DELAYS",
    "ChapterContentSnapshot",
    "CheckProjectResult",
    "CorrectedSegmentPlan",
    "ImportExecutionResult",
    "LineAnchorSnapshot",
    "StagingTransaction",
    "apply_corrections_to_split_plan",
    "check_project",
    "check_target_writable",
    "collect_referenced_line_numbers",
    "compute_incremental_diff",
    "has_actionable_warnings",
    "import_project",
    "inspect_recovery_artifacts",
    "load_correction_config",
    "load_snapshots_from_project",
    "preview_project",
    "rename_directory_with_retry",
    "wrap_unmodified_segments",
]

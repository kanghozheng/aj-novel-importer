"""Generic long-form text ETL adapter (core evidence layer only)."""

from __future__ import annotations

from pathlib import Path

from aj_novel_importer.adapters.base import BaseProjectAdapter
from aj_novel_importer.config import ProfileKind
from aj_novel_importer.exceptions import UsageOrConfigError


class GenericProjectAdapter(BaseProjectAdapter):
    """Adapter for general-purpose knowledge-base, corpus, and RAG preprocessing."""

    profile_name: ProfileKind = "generic"

    def derived_workspace_dirs(self) -> list[str]:
        return []

    def initialize_skeleton(
        self,
        target_root: Path,
        *,
        template_dir: Path | None = None,
    ) -> bool:
        if template_dir is not None:
            raise UsageOrConfigError("--template-dir cannot be used with --profile generic.")
        self._ensure_evidence_directories(target_root)
        return False


__all__ = ["GenericProjectAdapter"]

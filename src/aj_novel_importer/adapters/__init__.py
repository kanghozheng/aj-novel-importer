"""Output layout adapters for generic ETL and Clean-Room aj-novel projects."""

from __future__ import annotations

from aj_novel_importer.adapters.aj_novel import (
    AJ_DERIVED_WORKSPACE_DIRS,
    AjNovelProjectAdapter,
)
from aj_novel_importer.adapters.base import (
    IMMUTABLE_EVIDENCE_DIRS,
    PROTECTED_MANIFEST_FILES,
    BaseProjectAdapter,
    ProjectAdapterProtocol,
    render_import_report_markdown,
    resolve_safe_relative_path,
)
from aj_novel_importer.adapters.generic import GenericProjectAdapter
from aj_novel_importer.config import ProfileKind
from aj_novel_importer.exceptions import UsageOrConfigError


def get_project_adapter(profile: ProfileKind) -> BaseProjectAdapter:
    """Return the concrete adapter instance matching ``profile``."""
    if profile == "aj-novel":
        return AjNovelProjectAdapter()
    if profile == "generic":
        return GenericProjectAdapter()
    raise UsageOrConfigError(f"Unsupported profile: {profile!r}")


__all__ = [
    "AJ_DERIVED_WORKSPACE_DIRS",
    "IMMUTABLE_EVIDENCE_DIRS",
    "PROTECTED_MANIFEST_FILES",
    "AjNovelProjectAdapter",
    "BaseProjectAdapter",
    "GenericProjectAdapter",
    "ProjectAdapterProtocol",
    "get_project_adapter",
    "render_import_report_markdown",
    "resolve_safe_relative_path",
]

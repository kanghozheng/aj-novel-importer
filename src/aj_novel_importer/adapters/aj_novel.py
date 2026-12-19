"""Clean-Room MIT adapter for aj-novel downstream project workspace initialization."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Final

from aj_novel_importer.adapters.base import (
    IMMUTABLE_EVIDENCE_DIRS,
    PROTECTED_MANIFEST_FILES,
    BaseProjectAdapter,
    resolve_safe_relative_path,
)
from aj_novel_importer.config import ProfileKind
from aj_novel_importer.exceptions import UsageOrConfigError

AJ_DERIVED_WORKSPACE_DIRS: Final[tuple[str, ...]] = ("待确认", "审读")

_PENDING_PLACEHOLDER_TEXT: Final[str] = (
    "# 待确认工作区 (Pending Confirmation Workspace)\n\n"
    "- 本目录属于下游衍生理解层，用于存放待人工确认的逆向归纳草稿或变更建议。\n"
    "- 严禁将未经确认的推测写回只读证据目录 `正文/` 或 `project_materials/`。\n"
)

_AUDIT_PLACEHOLDER_TEXT: Final[str] = (
    "# 审读工作区 (Audit & Alignment Workspace)\n\n"
    "- 本目录用于存放下游一致性校验、批次审读笔记与大纲对照记录。\n"
    "- 原始正文事实以 `正文/` 与 `import_manifest.json` 为唯一权威基准。\n"
)


class AjNovelProjectAdapter(BaseProjectAdapter):
    """Clean-Room MIT novel workspace adapter with optional local ``--template-dir`` mount."""

    profile_name: ProfileKind = "aj-novel"

    def derived_workspace_dirs(self) -> list[str]:
        return list(AJ_DERIVED_WORKSPACE_DIRS)

    def initialize_skeleton(
        self,
        target_root: Path,
        *,
        template_dir: Path | None = None,
    ) -> bool:
        self._ensure_evidence_directories(target_root)

        for ws_dir in AJ_DERIVED_WORKSPACE_DIRS:
            (target_root / ws_dir).mkdir(parents=True, exist_ok=True)

        (target_root / "待确认" / "PLACEHOLDER.md").write_text(
            _PENDING_PLACEHOLDER_TEXT,
            encoding="utf-8",
            newline="\n",
        )
        (target_root / "审读" / "PLACEHOLDER.md").write_text(
            _AUDIT_PLACEHOLDER_TEXT,
            encoding="utf-8",
            newline="\n",
        )

        bootstrap_meta = {
            "adapter": "aj-novel",
            "license": "MIT",
            "immutable_evidence_dirs": list(IMMUTABLE_EVIDENCE_DIRS),
            "derived_workspace_dirs": list(AJ_DERIVED_WORKSPACE_DIRS),
            "external_template_applied": template_dir is not None,
        }
        (target_root / "workspace_meta.json").write_text(
            json.dumps(bootstrap_meta, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )

        if template_dir is None:
            return False

        return self._mount_external_template_dir(target_root, template_dir)

    def _mount_external_template_dir(self, target_root: Path, template_dir: Path) -> bool:
        if not template_dir.exists() or not template_dir.is_dir():
            raise UsageOrConfigError(
                f"--template-dir does not exist or is not a directory: {template_dir}"
            )

        protected_roots = set(IMMUTABLE_EVIDENCE_DIRS)
        copied_any = False

        for item in sorted(template_dir.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(template_dir)
            rel_posix = rel.as_posix()
            if rel.parts[0] in protected_roots or rel_posix in PROTECTED_MANIFEST_FILES:
                raise UsageOrConfigError(
                    f"External template file '{rel_posix}' conflicts with protected "
                    "immutable evidence or manifest paths."
                )
            dest = resolve_safe_relative_path(target_root, rel_posix)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, dest)
            copied_any = True

        return copied_any or True


__all__ = [
    "AJ_DERIVED_WORKSPACE_DIRS",
    "AjNovelProjectAdapter",
]

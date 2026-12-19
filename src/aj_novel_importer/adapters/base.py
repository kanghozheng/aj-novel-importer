"""Project output adapter protocol, safe path guards, and report renderer."""

from __future__ import annotations

import json
import shutil
from pathlib import Path, PurePosixPath
from typing import Final, Protocol

from aj_novel_importer.config import ProfileKind
from aj_novel_importer.contracts import ImportManifest
from aj_novel_importer.exceptions import UsageOrConfigError

IMMUTABLE_EVIDENCE_DIRS: Final[tuple[str, ...]] = ("正文", "project_materials")
PROTECTED_MANIFEST_FILES: Final[frozenset[str]] = frozenset(
    {"import_manifest.json", "import_report.md"}
)


def resolve_safe_relative_path(target_root: Path, rel_path: str) -> Path:
    """Resolve ``rel_path`` inside ``target_root`` while blocking any path traversal."""
    normalized = rel_path.replace("\\", "/").strip()
    if not normalized:
        raise UsageOrConfigError("Empty relative path is not permitted.")
    posix_rel = PurePosixPath(normalized)
    if posix_rel.is_absolute() or ".." in posix_rel.parts or ":" in posix_rel.parts[0]:
        raise UsageOrConfigError(f"Unsafe relative output path rejected: {rel_path!r}")

    root_resolved = target_root.resolve()
    candidate = (root_resolved / Path(*posix_rel.parts)).resolve()
    if root_resolved != candidate and root_resolved not in candidate.parents:
        raise UsageOrConfigError(f"Path escaped target root: {rel_path!r}")
    return candidate


class ProjectAdapterProtocol(Protocol):
    """Pluggable project layout adapter separating core evidence from downstream workspaces."""

    @property
    def profile_name(self) -> ProfileKind: ...

    def immutable_evidence_dirs(self) -> list[str]: ...

    def derived_workspace_dirs(self) -> list[str]: ...

    def initialize_skeleton(
        self,
        target_root: Path,
        *,
        template_dir: Path | None = None,
    ) -> bool: ...

    def write_chapter_evidence(
        self,
        target_root: Path,
        rel_path: str,
        utf8_bytes: bytes,
    ) -> Path: ...

    def write_material_evidence(
        self,
        target_root: Path,
        rel_path: str,
        source_path: Path,
    ) -> Path: ...

    def write_manifest_and_report(
        self,
        target_root: Path,
        manifest: ImportManifest,
        report_markdown: str,
    ) -> tuple[Path, Path]: ...


class BaseProjectAdapter:
    """Shared implementation for writing immutable evidence and manifest artifacts."""

    profile_name: ProfileKind = "generic"

    def immutable_evidence_dirs(self) -> list[str]:
        return list(IMMUTABLE_EVIDENCE_DIRS)

    def derived_workspace_dirs(self) -> list[str]:
        return []

    def _ensure_evidence_directories(self, target_root: Path) -> None:
        for dir_name in IMMUTABLE_EVIDENCE_DIRS:
            (target_root / dir_name).mkdir(parents=True, exist_ok=True)

    def initialize_skeleton(
        self,
        target_root: Path,
        *,
        template_dir: Path | None = None,
    ) -> bool:
        """Initialize base evidence directories; subclasses add profile workspaces."""
        _ = template_dir
        self._ensure_evidence_directories(target_root)
        return False

    def write_chapter_evidence(
        self,
        target_root: Path,
        rel_path: str,
        utf8_bytes: bytes,
    ) -> Path:
        """Write raw decoded UTF-8 chapter bytes verbatim (zero Markdown decoration)."""
        dest = resolve_safe_relative_path(target_root, rel_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(utf8_bytes)
        return dest

    def write_material_evidence(
        self,
        target_root: Path,
        rel_path: str,
        source_path: Path,
    ) -> Path:
        """Copy an auxiliary material file byte-for-byte into ``project_materials/``."""
        dest = resolve_safe_relative_path(target_root, rel_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_path, dest)
        return dest

    def write_manifest_and_report(
        self,
        target_root: Path,
        manifest: ImportManifest,
        report_markdown: str,
    ) -> tuple[Path, Path]:
        """Persist ``import_manifest.json`` and ``import_report.md`` in UTF-8."""
        manifest_path = target_root / "import_manifest.json"
        payload = json.loads(manifest.model_dump_json())
        formatted_json = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        manifest_path.write_text(formatted_json, encoding="utf-8", newline="\n")

        report_path = target_root / "import_report.md"
        report_path.write_text(report_markdown, encoding="utf-8", newline="\n")
        return (manifest_path, report_path)


def render_import_report_markdown(manifest: ImportManifest) -> str:
    """Render a deterministic, human-readable ETL audit report (100% original MIT)."""
    pm = manifest.project_metadata
    cap = manifest.capacity_report
    out = manifest.outline_status

    lines: list[str] = [
        f"# Import Audit Report: {pm.project_name}",
        "",
        "## 1. Summary & Governance Boundaries",
        f"- **Import ID**: `{manifest.import_id}`",
        f"- **Schema / Tool Version**: `{manifest.schema_version}` / `{manifest.tool_version}`",
        f"- **Profile / Extension**: `{pm.profile}` / `.{pm.chapter_ext}`",
        f"- **Config Fingerprint**: `{manifest.config_fingerprint}`",
        f"- **Immutable Evidence Dirs (Read-Only)**: `{', '.join(pm.immutable_evidence_dirs)}`",
        (
            f"- **Derived Workspace Dirs (Mutable)**: "
            f"`{', '.join(pm.derived_workspace_dirs) if pm.derived_workspace_dirs else '(none)'}`"
        ),
        f"- **External Template Applied**: `{pm.external_template_applied}`",
        "",
        "## 2. Source & Encoding Telemetry",
    ]

    if manifest.source_metadata is None:
        lines.append("- **Source Mode**: Materials-only bootstrap (no narrative source file)")
    else:
        sm = manifest.source_metadata
        lines.extend(
            [
                f"- **Original Filename**: `{sm.original_filename}`",
                f"- **Byte Size**: `{sm.byte_size}` bytes",
                f"- **Source SHA-256**: `{sm.source_sha256}`",
                (
                    f"- **Selected Encoding**: `{sm.selected_encoding}` "
                    f"(source=`{sm.encoding_source}`, confidence=`{sm.encoding_confidence:.4f}`)"
                ),
                f"- **Detected BOM**: `{sm.detected_bom or 'None'}`",
                (
                    f"- **Line Endings**: CRLF=`{sm.line_endings.get('crlf', 0)}`, "
                    f"LF=`{sm.line_endings.get('lf', 0)}`, CR=`{sm.line_endings.get('cr', 0)}`"
                ),
            ]
        )

    lines.extend(
        [
            "",
            "## 3. Capacity & Integrity Verification",
            f"- **Capacity Tier**: `{cap.capacity_tier}`",
            f"- **Storage Layout**: `{cap.storage_layout}`",
            f"- **Total Exported Chapters**: `{cap.total_chapters}`",
            (
                f"- **Character Counts**: raw=`{cap.total_raw_chars}`, "
                f"non_ws=`{cap.total_non_ws_chars}`, cjk=`{cap.total_cjk_chars}`"
            ),
            f"- **Total Project Bytes**: `{cap.total_project_bytes}`",
        ]
    )

    if manifest.integrity_report is not None:
        ir = manifest.integrity_report
        lines.extend(
            [
                f"- **Byte Coverage Complete**: `{ir.byte_coverage_complete}`",
                f"- **Unassigned Gap Bytes**: `{ir.unassigned_gap_bytes}`",
                f"- **Content Conservation Verified**: `{ir.content_conservation_verified}`",
                f"- **Non-Whitespace Stream SHA-256**: `{ir.exported_non_ws_sha256}`",
            ]
        )

    lines.extend(
        [
            "",
            "## 4. Outline Coverage & Downstream Handover",
            f"- **Outline Status**: `{out.status}`",
            f"- **Handover Mode**: `{out.handover_mode}`",
            f"- **Strict History/Plan Separation**: `{out.strict_history_plan_separation}`",
            f"- **Registered Materials**: `{len(manifest.materials)}`",
            f"- **Planned Batches**: `{len(manifest.batch_plans)}`",
        ]
    )

    lines.extend(["", "## 5. Low-Confidence Heading Candidates"])
    if not manifest.low_confidence_candidates:
        lines.append("- None.")
    else:
        for cand in manifest.low_confidence_candidates:
            reasons = ", ".join(cand.rejection_reasons)
            lines.append(
                f"- Line `{cand.line_no}` (byte `{cand.byte_start}`, "
                f"conf=`{cand.confidence:.2f}`, reasons=`[{reasons}]`): "
                f"`{cand.raw_line_preview}`"
            )

    lines.extend(["", "## 6. Diagnostics"])
    if not manifest.diagnostics:
        lines.append("- No diagnostic warnings or errors.")
    else:
        for diag in manifest.diagnostics:
            loc = f" (line {diag.line_no})" if diag.line_no is not None else ""
            lines.append(f"- **[{diag.severity.upper()}]** `{diag.code}`{loc}: {diag.message}")

    lines.append("")
    return "\n".join(lines)


__all__ = [
    "IMMUTABLE_EVIDENCE_DIRS",
    "PROTECTED_MANIFEST_FILES",
    "BaseProjectAdapter",
    "ProjectAdapterProtocol",
    "render_import_report_markdown",
    "resolve_safe_relative_path",
]

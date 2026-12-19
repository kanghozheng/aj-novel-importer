"""Runtime configuration model and deterministic configuration payload builder."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from aj_novel_importer.exceptions import UsageOrConfigError

ProfileKind = Literal["aj-novel", "generic"]
ChapterExtKind = Literal["md", "txt"]
OutlineStatusKind = Literal["complete", "partial", "none", "unknown"]
LargeFilePolicyKind = Literal["warn", "block", "allow"]
StorageLayoutPreferenceKind = Literal["auto", "flat", "volume_partitioned", "bucket_partitioned"]


def default_chapter_ext_for_profile(profile: ProfileKind) -> ChapterExtKind:
    """Return the profile-decoupled default exported chapter file extension.

    Review Revision #1:
    - ``aj-novel`` defaults to ``"md"`` (content remains 100% unmodified raw text).
    - ``generic`` defaults to ``"txt"``.
    """
    return "md" if profile == "aj-novel" else "txt"


@dataclass(frozen=True, slots=True, init=False)
class ImportConfig:
    """Immutable runtime configuration for preview, import, and incremental pipelines.

    Note on ``dry_run`` (Review Revision #4):
    When ``dry_run=True``, execution performs pure read-only computation and memory
    validation with zero staging directory creation and zero disk writes.
    """

    source_path: Path | None
    output_dir: Path | None
    profile: ProfileKind
    chapter_ext: ChapterExtKind
    encoding: str
    target_batch_chars: int
    rules_path: Path | None
    corrections_path: Path | None
    template_dir: Path | None
    material_paths: tuple[Path, ...]
    confirmed_material_types: tuple[tuple[str, str], ...]
    default_confirmed_material_type: str | None
    outline_status: OutlineStatusKind
    dry_run: bool
    force: bool
    strict_warnings: bool
    soft_source_mb: float
    max_source_mb: float
    soft_project_mb: float
    max_project_mb: float
    soft_chapters: int
    max_chapters: int
    bucket_partition_threshold: int
    bucket_size: int
    memory_limit_mb: int
    large_file_policy: LargeFilePolicyKind
    storage_layout_preference: StorageLayoutPreferenceKind
    fuzzy_pool_prefilter_threshold: int

    def __init__(
        self,
        *,
        source_path: Path | None = None,
        output_dir: Path | None = None,
        profile: ProfileKind = "aj-novel",
        chapter_ext: ChapterExtKind | None = None,
        encoding: str = "auto",
        target_batch_chars: int = 30_000,
        rules_path: Path | None = None,
        corrections_path: Path | None = None,
        template_dir: Path | None = None,
        material_paths: Sequence[Path] = (),
        confirmed_material_types: Mapping[str, str] | Sequence[tuple[str, str]] = (),
        default_confirmed_material_type: str | None = None,
        outline_status: OutlineStatusKind = "unknown",
        dry_run: bool = False,
        force: bool = False,
        strict_warnings: bool = False,
        soft_source_mb: float = 20.0,
        max_source_mb: float = 200.0,
        soft_project_mb: float = 100.0,
        max_project_mb: float = 500.0,
        soft_chapters: int = 5_000,
        max_chapters: int = 20_000,
        bucket_partition_threshold: int = 1_000,
        bucket_size: int = 500,
        memory_limit_mb: int = 1_024,
        large_file_policy: LargeFilePolicyKind = "warn",
        storage_layout_preference: StorageLayoutPreferenceKind = "auto",
        fuzzy_pool_prefilter_threshold: int = 200,
    ) -> None:
        if profile not in ("aj-novel", "generic"):
            raise UsageOrConfigError(f"Unsupported profile: {profile!r}")

        resolved_ext: ChapterExtKind = (
            default_chapter_ext_for_profile(profile) if chapter_ext is None else chapter_ext
        )
        if resolved_ext not in ("md", "txt"):
            raise UsageOrConfigError(f"Unsupported chapter_ext: {resolved_ext!r}")

        if profile == "generic" and template_dir is not None:
            raise UsageOrConfigError(
                "--template-dir is only supported when --profile is 'aj-novel'."
            )

        if target_batch_chars <= 0:
            raise UsageOrConfigError("target_batch_chars must be > 0.")
        if max_source_mb <= 0 or soft_source_mb <= 0 or soft_source_mb > max_source_mb:
            raise UsageOrConfigError("Invalid source MB capacity thresholds.")
        if max_project_mb <= 0 or soft_project_mb <= 0 or soft_project_mb > max_project_mb:
            raise UsageOrConfigError("Invalid project MB capacity thresholds.")
        if max_chapters <= 0 or soft_chapters <= 0 or soft_chapters > max_chapters:
            raise UsageOrConfigError("Invalid chapter count capacity thresholds.")
        if bucket_partition_threshold <= 0 or bucket_size <= 0:
            raise UsageOrConfigError("bucket_partition_threshold and bucket_size must be > 0.")
        if memory_limit_mb <= 0:
            raise UsageOrConfigError("memory_limit_mb must be > 0.")
        if fuzzy_pool_prefilter_threshold <= 0:
            raise UsageOrConfigError("fuzzy_pool_prefilter_threshold must be > 0.")

        if isinstance(confirmed_material_types, Mapping):
            normalized_pairs = tuple(sorted(confirmed_material_types.items()))
        else:
            normalized_pairs = tuple(sorted(confirmed_material_types))

        object.__setattr__(self, "source_path", source_path)
        object.__setattr__(self, "output_dir", output_dir)
        object.__setattr__(self, "profile", profile)
        object.__setattr__(self, "chapter_ext", resolved_ext)
        object.__setattr__(self, "encoding", encoding.strip() or "auto")
        object.__setattr__(self, "target_batch_chars", target_batch_chars)
        object.__setattr__(self, "rules_path", rules_path)
        object.__setattr__(self, "corrections_path", corrections_path)
        object.__setattr__(self, "template_dir", template_dir)
        object.__setattr__(self, "material_paths", tuple(material_paths))
        object.__setattr__(self, "confirmed_material_types", normalized_pairs)
        object.__setattr__(self, "default_confirmed_material_type", default_confirmed_material_type)
        object.__setattr__(self, "outline_status", outline_status)
        object.__setattr__(self, "dry_run", dry_run)
        object.__setattr__(self, "force", force)
        object.__setattr__(self, "strict_warnings", strict_warnings)
        object.__setattr__(self, "soft_source_mb", float(soft_source_mb))
        object.__setattr__(self, "max_source_mb", float(max_source_mb))
        object.__setattr__(self, "soft_project_mb", float(soft_project_mb))
        object.__setattr__(self, "max_project_mb", float(max_project_mb))
        object.__setattr__(self, "soft_chapters", soft_chapters)
        object.__setattr__(self, "max_chapters", max_chapters)
        object.__setattr__(self, "bucket_partition_threshold", bucket_partition_threshold)
        object.__setattr__(self, "bucket_size", bucket_size)
        object.__setattr__(self, "memory_limit_mb", memory_limit_mb)
        object.__setattr__(self, "large_file_policy", large_file_policy)
        object.__setattr__(self, "storage_layout_preference", storage_layout_preference)
        object.__setattr__(self, "fuzzy_pool_prefilter_threshold", fuzzy_pool_prefilter_threshold)

    def to_fingerprint_payload(self) -> dict[str, object]:
        """Return a deterministic dictionary of semantic options affecting ETL outputs."""
        return {
            "profile": self.profile,
            "chapter_ext": self.chapter_ext,
            "encoding": self.encoding.lower(),
            "target_batch_chars": self.target_batch_chars,
            "confirmed_material_types": [list(item) for item in self.confirmed_material_types],
            "default_confirmed_material_type": self.default_confirmed_material_type,
            "outline_status": self.outline_status,
            "bucket_partition_threshold": self.bucket_partition_threshold,
            "bucket_size": self.bucket_size,
            "storage_layout_preference": self.storage_layout_preference,
            "fuzzy_pool_prefilter_threshold": self.fuzzy_pool_prefilter_threshold,
        }


__all__ = [
    "ChapterExtKind",
    "ImportConfig",
    "LargeFilePolicyKind",
    "OutlineStatusKind",
    "ProfileKind",
    "StorageLayoutPreferenceKind",
    "default_chapter_ext_for_profile",
]

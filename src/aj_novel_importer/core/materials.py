"""Auxiliary project material scanning, SHA-256 deduplication, and type hints (stdlib-only)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from aj_novel_importer.core.encoding import detect_file_encoding
from aj_novel_importer.core.numbering import sanitize_windows_path_component
from aj_novel_importer.core.reader import BinaryLineStreamReader
from aj_novel_importer.exceptions import EncodingBlockedError, UsageOrConfigError

MaterialCategory = Literal[
    "outline",
    "worldbuilding",
    "character_sheet",
    "timeline",
    "style_note",
    "reference_doc",
    "unconfirmed",
]
MaterialImportStatus = Literal[
    "imported",
    "deduplicated_alias",
    "skipped_unsupported",
    "failed",
]

VALID_CONFIRMED_MATERIAL_TYPES: Final[frozenset[str]] = frozenset(
    {
        "outline",
        "worldbuilding",
        "character_sheet",
        "timeline",
        "style_note",
        "reference_doc",
    }
)
SUPPORTED_MATERIAL_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".txt", ".md", ".json", ".yaml", ".yml"}
)

_FILENAME_HINT_KEYWORDS: Final[tuple[tuple[tuple[str, ...], str], ...]] = (
    (("大纲", "细纲", "卷纲", "总纲", "梗概", "outline", "synopsis"), "outline"),
    (("世界", "设定", "体系", "地理", "势力", "world", "lore", "setting"), "worldbuilding"),
    (("人物", "角色", "人设", "群像", "character", "cast"), "character_sheet"),
    (("时间线", "年表", "编年", "timeline", "chronology"), "timeline"),
    (("文风", "规则", "写法", "注意事项", "style"), "style_note"),
)


@dataclass(frozen=True, slots=True)
class ScannedMaterialItem:
    """Pure-stdlib material scan record prior to contract model serialization."""

    material_id: str
    source_path: Path
    original_filename: str
    material_type: MaterialCategory
    inferred_type_hint: str | None
    user_confirmed_type: bool
    rel_path: str | None
    source_sha256: str
    file_size: int
    detected_encoding: str | None
    import_status: MaterialImportStatus
    duplicate_of_material_id: str | None
    error_message: str | None = None


def infer_material_type_hint(filename: str) -> str | None:
    """Infer a non-authoritative category hint from filename keywords.

    Anti-assumption Iron Law:
    This hint MUST NEVER be promoted to ``material_type`` unless explicitly confirmed
    by the user via ``confirmed_types`` or ``default_confirmed_type``.
    """
    lowered = filename.lower()
    for keywords, category in _FILENAME_HINT_KEYWORDS:
        if any(kw in lowered for kw in keywords):
            return category
    return None


def _compute_file_sha256_and_size(path: Path) -> tuple[str, int]:
    hasher = hashlib.sha256()
    total_size = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65_536)
            if not chunk:
                break
            total_size += len(chunk)
            hasher.update(chunk)
    return (hasher.hexdigest(), total_size)


def _stdlib_basic_yaml_sanity_check(text: str) -> None:
    """Lightweight stdlib-only YAML structural sanity check when no external parser is injected."""
    for idx, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip(" ")
        if stripped.startswith("\t"):
            raise ValueError(f"YAML forbids leading tab indentation (line {idx}).")
        if "\x00" in line:
            raise ValueError(f"Null byte forbidden in YAML document (line {idx}).")


def _expand_material_files(paths: Sequence[Path]) -> list[Path]:
    discovered: list[Path] = []
    seen_resolved: set[Path] = set()
    for entry in paths:
        if not entry.exists():
            raise UsageOrConfigError(f"Material path does not exist: {entry}")
        if entry.is_file():
            resolved = entry.resolve()
            if resolved not in seen_resolved:
                seen_resolved.add(resolved)
                discovered.append(entry)
        elif entry.is_dir():
            for child in sorted(entry.rglob("*")):
                if child.is_file():
                    resolved = child.resolve()
                    if resolved not in seen_resolved:
                        seen_resolved.add(resolved)
                        discovered.append(child)
        else:
            raise UsageOrConfigError(f"Unsupported material filesystem entry: {entry}")
    return discovered


def _resolve_confirmed_type(
    file_path: Path,
    *,
    confirmed_types: Mapping[str, str],
    default_confirmed_type: str | None,
) -> tuple[MaterialCategory, bool]:
    candidates = (
        str(file_path),
        file_path.as_posix(),
        file_path.name,
    )
    chosen: str | None = None
    for key in candidates:
        if key in confirmed_types:
            chosen = confirmed_types[key]
            break
    if chosen is None and default_confirmed_type is not None:
        chosen = default_confirmed_type

    if chosen is None:
        return ("unconfirmed", False)

    normalized = chosen.strip().lower()
    if normalized not in VALID_CONFIRMED_MATERIAL_TYPES:
        raise UsageOrConfigError(
            f"Invalid confirmed material_type {chosen!r} for '{file_path.name}'. "
            f"Valid confirmed types: {sorted(VALID_CONFIRMED_MATERIAL_TYPES)}"
        )
    return (normalized, True)  # type: ignore[return-value]


def scan_project_materials(
    paths: Sequence[Path],
    *,
    confirmed_types: Mapping[str, str] | None = None,
    default_confirmed_type: str | None = None,
    explicit_encoding: str = "auto",
    yaml_validator: Callable[[str], None] | None = None,
    materials_dir_name: str = "project_materials",
) -> tuple[ScannedMaterialItem, ...]:
    """Scan, validate, deduplicate (by SHA-256), and register auxiliary project materials."""
    confirmed_map: Mapping[str, str] = {} if confirmed_types is None else confirmed_types
    files = _expand_material_files(paths)
    results: list[ScannedMaterialItem] = []
    seen_hash_to_primary: dict[str, tuple[str, str]] = {}  # sha256 -> (material_id, rel_path)

    safe_dir = sanitize_windows_path_component(materials_dir_name, fallback="project_materials")
    pad = max(4, len(str(max(1, len(files)))))

    for idx, fpath in enumerate(files, start=1):
        mat_id = f"mat_{idx:0{pad}d}"
        orig_name = fpath.name
        hint = infer_material_type_hint(orig_name)
        mat_type, is_confirmed = _resolve_confirmed_type(
            fpath,
            confirmed_types=confirmed_map,
            default_confirmed_type=default_confirmed_type,
        )
        sha256_hex, size_bytes = _compute_file_sha256_and_size(fpath)
        ext = fpath.suffix.lower()

        if ext not in SUPPORTED_MATERIAL_EXTENSIONS:
            results.append(
                ScannedMaterialItem(
                    material_id=mat_id,
                    source_path=fpath,
                    original_filename=orig_name,
                    material_type=mat_type,
                    inferred_type_hint=hint,
                    user_confirmed_type=is_confirmed,
                    rel_path=None,
                    source_sha256=sha256_hex,
                    file_size=size_bytes,
                    detected_encoding=None,
                    import_status="skipped_unsupported",
                    duplicate_of_material_id=None,
                    error_message=(
                        f"Unsupported extension '{ext}' in 1.0 (convert to TXT/MD/JSON/YAML)."
                    ),
                )
            )
            continue

        # Deduplicate exact byte-identical files before re-storing on disk
        if sha256_hex in seen_hash_to_primary:
            primary_id, primary_rel = seen_hash_to_primary[sha256_hex]
            results.append(
                ScannedMaterialItem(
                    material_id=mat_id,
                    source_path=fpath,
                    original_filename=orig_name,
                    material_type=mat_type,
                    inferred_type_hint=hint,
                    user_confirmed_type=is_confirmed,
                    rel_path=primary_rel,
                    source_sha256=sha256_hex,
                    file_size=size_bytes,
                    detected_encoding=None,
                    import_status="deduplicated_alias",
                    duplicate_of_material_id=primary_id,
                )
            )
            continue

        # Validate text encoding & structured syntax
        try:
            enc_res = detect_file_encoding(fpath, explicit_encoding=explicit_encoding)
            decoded_lines = [
                line.text
                for line in BinaryLineStreamReader(fpath, encoding=enc_res.selected_encoding)
            ]
            full_text = "\n".join(decoded_lines)
            if ext == ".json":
                json.loads(full_text)
            elif ext in (".yaml", ".yml"):
                _stdlib_basic_yaml_sanity_check(full_text)
                if yaml_validator is not None:
                    yaml_validator(full_text)
        except (EncodingBlockedError, ValueError) as exc:
            results.append(
                ScannedMaterialItem(
                    material_id=mat_id,
                    source_path=fpath,
                    original_filename=orig_name,
                    material_type=mat_type,
                    inferred_type_hint=hint,
                    user_confirmed_type=is_confirmed,
                    rel_path=None,
                    source_sha256=sha256_hex,
                    file_size=size_bytes,
                    detected_encoding=None,
                    import_status="failed",
                    duplicate_of_material_id=None,
                    error_message=str(exc),
                )
            )
            continue

        stem = fpath.stem
        safe_stem = sanitize_windows_path_component(stem, max_length=60, fallback="material")
        rel_path = f"{safe_dir}/{mat_id}_{safe_stem}{ext}"
        seen_hash_to_primary[sha256_hex] = (mat_id, rel_path)

        results.append(
            ScannedMaterialItem(
                material_id=mat_id,
                source_path=fpath,
                original_filename=orig_name,
                material_type=mat_type,
                inferred_type_hint=hint,
                user_confirmed_type=is_confirmed,
                rel_path=rel_path,
                source_sha256=sha256_hex,
                file_size=size_bytes,
                detected_encoding=enc_res.selected_encoding,
                import_status="imported",
                duplicate_of_material_id=None,
            )
        )

    return tuple(results)


__all__ = [
    "SUPPORTED_MATERIAL_EXTENSIONS",
    "VALID_CONFIRMED_MATERIAL_TYPES",
    "MaterialCategory",
    "MaterialImportStatus",
    "ScannedMaterialItem",
    "infer_material_type_hint",
    "scan_project_materials",
]

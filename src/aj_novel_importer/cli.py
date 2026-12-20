"""Command-line interface (preview / import / check) and exit-code dispatcher."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import Annotated, TextIO

import typer
from pydantic import ValidationError

from aj_novel_importer import __version__
from aj_novel_importer.analysis.capacity import evaluate_capacity, sample_memory_usage_mb
from aj_novel_importer.config import (
    ChapterExtKind,
    ImportConfig,
    LargeFilePolicyKind,
    OutlineStatusKind,
    ProfileKind,
)
from aj_novel_importer.exceptions import (
    EXIT_INTERNAL_ERROR,
    EXIT_OK,
    EXIT_OK_WITH_WARNINGS,
    EXIT_USAGE_OR_CONFIG_ERROR,
    ImporterError,
    TargetConflictOrLockedError,
    UsageOrConfigError,
)
from aj_novel_importer.services import (
    check_project,
    has_actionable_warnings,
    import_project,
    preview_project,
)
from aj_novel_importer.services.input_protection import check_input_overlap


class ProfileOption(StrEnum):
    AJ_NOVEL = "aj-novel"
    GENERIC = "generic"


class ChapterExtOption(StrEnum):
    MD = "md"
    TXT = "txt"


class OutlineStatusOption(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    NONE = "none"
    UNKNOWN = "unknown"


class LargeFilePolicyOption(StrEnum):
    WARN = "warn"
    BLOCK = "block"
    ALLOW = "allow"


app = typer.Typer(
    name="aj-novel-import",
    help="aj-novel-importer: Long-form Text ETL & Project Initialization Engine.",
    add_completion=False,
    no_args_is_help=True,
)


def _safe_write_line(message: str, *, err: bool = False) -> None:
    stream: TextIO = sys.stderr if err else sys.stdout
    line = message if message.endswith("\n") else message + "\n"
    try:
        stream.write(line)
        stream.flush()
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "utf-8"
        buf = getattr(stream, "buffer", None)
        if buf is not None:
            buf.write(line.encode(enc, errors="replace"))
            buf.flush()


def _parse_material_type_specs(
    specs: Sequence[str],
) -> tuple[dict[str, str], str | None]:
    by_key: dict[str, str] = {}
    global_default: str | None = None

    for raw in specs:
        cleaned = raw.strip()
        if not cleaned:
            continue
        if "=" in cleaned:
            key, val = cleaned.split("=", 1)
            k_clean = key.strip()
            v_clean = val.strip()
            if not k_clean or not v_clean:
                raise UsageOrConfigError(
                    f"Malformed --material-type mapping {raw!r}; expected 'filename=type'."
                )
            by_key[k_clean] = v_clean
        else:
            if global_default is not None and global_default != cleaned:
                raise UsageOrConfigError(
                    "Multiple global --material-type values supplied; "
                    "use 'filename=type' syntax for per-file bindings."
                )
            global_default = cleaned

    return (by_key, global_default)


def _version_callback(value: bool) -> None:
    if value:
        _safe_write_line(f"aj-novel-importer {__version__}")
        raise typer.Exit(code=EXIT_OK)


@app.callback()
def _root_callback(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            help="Show version and exit.",
            callback=_version_callback,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """Root CLI callback."""
    _ = version


@app.command("preview")
def preview_cmd(
    source: Annotated[
        Path | None,
        typer.Option("--source", "-s", help="Path to the raw long-form source text file."),
    ] = None,
    report_out: Annotated[
        Path | None,
        typer.Option("--report-out", help="Optional path to save preview manifest JSON."),
    ] = None,
    profile: Annotated[
        ProfileOption,
        typer.Option("--profile", help="Target project layout profile."),
    ] = ProfileOption.AJ_NOVEL,
    chapter_ext: Annotated[
        ChapterExtOption | None,
        typer.Option("--chapter-ext", help="Override exported chapter extension (md|txt)."),
    ] = None,
    encoding: Annotated[
        str,
        typer.Option("--encoding", help="Source character encoding or 'auto'."),
    ] = "auto",
    target_batch_chars: Annotated[
        int,
        typer.Option("--target-batch-chars", help="Target raw characters per batch."),
    ] = 30_000,
    rules: Annotated[
        Path | None,
        typer.Option("--rules", help="Custom heading regex rules file (JSON/YAML)."),
    ] = None,
    corrections: Annotated[
        Path | None,
        typer.Option("--corrections", help="Manual CorrectionConfig file (JSON/YAML)."),
    ] = None,
    materials: Annotated[
        list[Path] | None,
        typer.Option("--materials", help="Auxiliary material file or directory (repeatable)."),
    ] = None,
    material_type: Annotated[
        list[str] | None,
        typer.Option(
            "--material-type",
            help="Explicitly confirm material category ('type' or 'filename=type').",
        ),
    ] = None,
    outline_status: Annotated[
        OutlineStatusOption,
        typer.Option("--outline-status", help="Author outline completeness status."),
    ] = OutlineStatusOption.UNKNOWN,
    max_source_mb: Annotated[
        float,
        typer.Option("--max-source-mb", help="Hard upper limit for single source file (MB)."),
    ] = 200.0,
    max_project_mb: Annotated[
        float,
        typer.Option("--max-project-mb", help="Hard upper limit for total project inputs (MB)."),
    ] = 500.0,
    max_chapters: Annotated[
        int,
        typer.Option("--max-chapters", help="Hard upper limit for total chapters."),
    ] = 20_000,
    memory_limit_mb: Annotated[
        int,
        typer.Option("--memory-limit-mb", help="Process memory budget limit (MB)."),
    ] = 1_024,
    large_file_policy: Annotated[
        LargeFilePolicyOption,
        typer.Option("--large-file-policy", help="Policy when soft capacity threshold is hit."),
    ] = LargeFilePolicyOption.WARN,
    strict_warnings: Annotated[
        bool,
        typer.Option("--strict-warnings", help="Exit with code 10 if warnings are present."),
    ] = False,
) -> int:
    """Read-only structural scan, encoding evaluation, and batch preview (zero project writes)."""
    by_key, default_type = _parse_material_type_specs(material_type or [])
    ext_val: ChapterExtKind | None = chapter_ext.value if chapter_ext is not None else None
    prof_val: ProfileKind = profile.value
    out_val: OutlineStatusKind = outline_status.value
    pol_val: LargeFilePolicyKind = large_file_policy.value

    cfg = ImportConfig(
        source_path=source,
        output_dir=None,
        profile=prof_val,
        chapter_ext=ext_val,
        encoding=encoding,
        target_batch_chars=target_batch_chars,
        rules_path=rules,
        corrections_path=corrections,
        material_paths=materials or [],
        confirmed_material_types=by_key,
        default_confirmed_material_type=default_type,
        outline_status=out_val,
        dry_run=True,
        strict_warnings=strict_warnings,
        soft_source_mb=min(20.0, max_source_mb),
        max_source_mb=max_source_mb,
        soft_project_mb=min(100.0, max_project_mb),
        max_project_mb=max_project_mb,
        max_chapters=max_chapters,
        soft_chapters=min(5_000, max_chapters),
        memory_limit_mb=memory_limit_mb,
        large_file_policy=pol_val,
    )

    res = preview_project(cfg)
    if report_out is not None:
        check_input_overlap(cfg, report_out, directory=False)
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(res.manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")

    _safe_write_line(res.report_markdown)
    if strict_warnings and has_actionable_warnings(res.manifest):
        return EXIT_OK_WITH_WARNINGS
    return EXIT_OK


@app.command("import")
def import_cmd(
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Target project directory to initialize."),
    ],
    source: Annotated[
        Path | None,
        typer.Option("--source", "-s", help="Path to the raw long-form source text file."),
    ] = None,
    profile: Annotated[
        ProfileOption,
        typer.Option("--profile", help="Target project layout profile."),
    ] = ProfileOption.AJ_NOVEL,
    chapter_ext: Annotated[
        ChapterExtOption | None,
        typer.Option("--chapter-ext", help="Override exported chapter extension (md|txt)."),
    ] = None,
    encoding: Annotated[
        str,
        typer.Option("--encoding", help="Source character encoding or 'auto'."),
    ] = "auto",
    target_batch_chars: Annotated[
        int,
        typer.Option("--target-batch-chars", help="Target raw characters per batch."),
    ] = 30_000,
    rules: Annotated[
        Path | None,
        typer.Option("--rules", help="Custom heading regex rules file (JSON/YAML)."),
    ] = None,
    corrections: Annotated[
        Path | None,
        typer.Option("--corrections", help="Manual CorrectionConfig file (JSON/YAML)."),
    ] = None,
    template_dir: Annotated[
        Path | None,
        typer.Option(
            "--template-dir",
            help="Optional local external template directory (aj-novel profile only).",
        ),
    ] = None,
    materials: Annotated[
        list[Path] | None,
        typer.Option("--materials", help="Auxiliary material file or directory (repeatable)."),
    ] = None,
    material_type: Annotated[
        list[str] | None,
        typer.Option(
            "--material-type",
            help="Explicitly confirm material category ('type' or 'filename=type').",
        ),
    ] = None,
    outline_status: Annotated[
        OutlineStatusOption,
        typer.Option("--outline-status", help="Author outline completeness status."),
    ] = OutlineStatusOption.UNKNOWN,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Validate full pipeline in memory with zero disk writes."),
    ] = False,
    force: Annotated[
        bool,
        typer.Option("--force", help="Safely back up and replace an existing output directory."),
    ] = False,
    max_source_mb: Annotated[
        float,
        typer.Option("--max-source-mb", help="Hard upper limit for single source file (MB)."),
    ] = 200.0,
    max_project_mb: Annotated[
        float,
        typer.Option("--max-project-mb", help="Hard upper limit for total project inputs (MB)."),
    ] = 500.0,
    max_chapters: Annotated[
        int,
        typer.Option("--max-chapters", help="Hard upper limit for total chapters."),
    ] = 20_000,
    memory_limit_mb: Annotated[
        int,
        typer.Option("--memory-limit-mb", help="Process memory budget limit (MB)."),
    ] = 1_024,
    large_file_policy: Annotated[
        LargeFilePolicyOption,
        typer.Option("--large-file-policy", help="Policy when soft capacity threshold is hit."),
    ] = LargeFilePolicyOption.WARN,
    strict_warnings: Annotated[
        bool,
        typer.Option("--strict-warnings", help="Exit with code 10 if warnings are present."),
    ] = False,
) -> int:
    """Execute streaming ETL import, integrity conservation checks, and atomic project commit."""
    by_key, default_type = _parse_material_type_specs(material_type or [])
    ext_val: ChapterExtKind | None = chapter_ext.value if chapter_ext is not None else None
    prof_val: ProfileKind = profile.value
    out_val: OutlineStatusKind = outline_status.value
    pol_val: LargeFilePolicyKind = large_file_policy.value

    cfg = ImportConfig(
        source_path=source,
        output_dir=output,
        profile=prof_val,
        chapter_ext=ext_val,
        encoding=encoding,
        target_batch_chars=target_batch_chars,
        rules_path=rules,
        corrections_path=corrections,
        template_dir=template_dir,
        material_paths=materials or [],
        confirmed_material_types=by_key,
        default_confirmed_material_type=default_type,
        outline_status=out_val,
        dry_run=dry_run,
        force=force,
        strict_warnings=strict_warnings,
        soft_source_mb=min(20.0, max_source_mb),
        max_source_mb=max_source_mb,
        soft_project_mb=min(100.0, max_project_mb),
        max_project_mb=max_project_mb,
        max_chapters=max_chapters,
        soft_chapters=min(5_000, max_chapters),
        memory_limit_mb=memory_limit_mb,
        large_file_policy=pol_val,
    )

    res = import_project(cfg)
    mode_tag = "[DRY-RUN]" if res.dry_run else "[IMPORTED]"
    mf = res.manifest
    _safe_write_line(
        f"{mode_tag} import_id={mf.import_id} profile={mf.project_metadata.profile} "
        f"ext=.{mf.project_metadata.chapter_ext} chapters={len(mf.chapters)} "
        f"materials={len(mf.materials)} batches={len(mf.batch_plans)} "
        f"target='{output}'"
    )

    if force and not dry_run:
        _safe_write_line(
            "Previous trees, if any, are retained as sibling .aj_backup_* directories."
        )
    if strict_warnings and has_actionable_warnings(mf):
        return EXIT_OK_WITH_WARNINGS
    return EXIT_OK


@app.command("recover")
def recover_cmd(project_dir: Path) -> int:
    """After stopping other writers, restore a missing project or verify an existing one."""
    from aj_novel_importer.services.recovery import pending_transaction

    target = project_dir.resolve()
    journal, backup = pending_transaction(target)
    if not target.exists():
        if not backup.is_dir() or project_dir.is_symlink():
            raise TargetConflictOrLockedError(
                "No verified backup available.", error_code="MISSING_BACKUP"
            )
        check_project(backup)
        backup.rename(target)
    # Never replace an existing destination. Preserve any staging and backup for review.
    check_project(target)
    journal.rename(journal.with_suffix(".resolved"))
    _safe_write_line(f"[RECOVERED] verified={target} journal={journal.stem}")
    return EXIT_OK


@app.command("check")
def check_cmd(
    project_dir: Annotated[
        Path | None,
        typer.Argument(help="Initialized project directory to audit."),
    ] = None,
    output_opt: Annotated[
        Path | None,
        typer.Option("--project-dir", "--output", "-o", help="Project directory to audit."),
    ] = None,
    memory_limit_mb: Annotated[
        int,
        typer.Option("--memory-limit-mb", help="Process memory budget limit (MB)."),
    ] = 1_024,
    strict_warnings: Annotated[
        bool,
        typer.Option("--strict-warnings", help="Exit with code 10 if warnings are present."),
    ] = False,
) -> int:
    """Audit an initialized project for manifest validity, tampering, and crash journals."""
    target = output_opt if output_opt is not None else project_dir
    if target is None:
        raise UsageOrConfigError(
            "Missing target project directory; pass <PROJECT_DIR> or --project-dir."
        )
    if memory_limit_mb <= 0:
        raise UsageOrConfigError("memory_limit_mb must be > 0.")

    chk = check_project(target)
    rss_mb, traced_mb = sample_memory_usage_mb()
    evaluate_capacity(
        total_source_bytes=0,
        memory_limit_mb=memory_limit_mb,
        observed_rss_mb=rss_mb,
        observed_tracemalloc_mb=traced_mb,
    )

    for issue in chk.recovery_issues:
        _safe_write_line(f"[WARNING:{issue.code}] {issue.message}", err=True)

    _safe_write_line(
        f"[CHECK_OK] import_id={chk.manifest.import_id} "
        f"verified_chapters={chk.verified_chapter_count} "
        f"verified_materials={chk.verified_material_count} "
        f"recovery_warnings={len(chk.recovery_issues)}"
    )

    if strict_warnings and (chk.recovery_issues or has_actionable_warnings(chk.manifest)):
        return EXIT_OK_WITH_WARNINGS
    return EXIT_OK


def run_cli(argv: Sequence[str] | None = None) -> int:
    """Invoke the Typer application with ``standalone_mode=False`` and map exit codes."""
    args_list = list(argv) if argv is not None else None
    try:
        outcome = app(
            args=args_list,
            prog_name="aj-novel-import",
            standalone_mode=False,
        )
    except typer.Exit as exc:
        return int(exc.exit_code)
    except ImporterError as exc:
        _safe_write_line(f"[ERROR:{exc.error_code}] {exc.message}", err=True)
        return int(exc.exit_code)
    except ValidationError as exc:
        _safe_write_line(f"[ERROR:SCHEMA_VALIDATION_ERROR] {exc}", err=True)
        return EXIT_USAGE_OR_CONFIG_ERROR
    except typer.TyperException as exc:
        _safe_write_line(f"[ERROR:CLI_USAGE_ERROR] {exc.format_message()}", err=True)
        return EXIT_USAGE_OR_CONFIG_ERROR
    except (typer.Abort, KeyboardInterrupt):
        _safe_write_line("[ABORTED] Operation interrupted.", err=True)
        return EXIT_INTERNAL_ERROR
    except Exception as exc:
        _safe_write_line(f"[ERROR:INTERNAL_ERROR] {exc}", err=True)
        return EXIT_INTERNAL_ERROR

    if isinstance(outcome, int):
        return outcome
    return EXIT_OK


def main() -> None:
    """Console script entrypoint registered in ``pyproject.toml``."""
    raise SystemExit(run_cli())


__all__ = [
    "ChapterExtOption",
    "LargeFilePolicyOption",
    "OutlineStatusOption",
    "ProfileOption",
    "app",
    "check_cmd",
    "import_cmd",
    "main",
    "preview_cmd",
    "run_cli",
]

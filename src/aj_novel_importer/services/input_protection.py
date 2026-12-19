"""Reject output locations that would overwrite or remove supplied inputs."""

from pathlib import Path

from aj_novel_importer.config import ImportConfig
from aj_novel_importer.exceptions import TargetConflictOrLockedError


def check_input_overlap(config: ImportConfig, output: Path, *, directory: bool) -> None:
    """Check both the input directory entry and its resolved destination before writing."""
    inputs = (
        config.source_path,
        config.rules_path,
        config.corrections_path,
        config.template_dir,
        *config.material_paths,
    )
    try:
        target = output.resolve()
        for path in inputs:
            if path is None:
                continue
            resolved = path.resolve()
            if directory:
                # A link inside the replaced tree would disappear even if it points outside.
                conflict = resolved.is_relative_to(target) or path.absolute().is_relative_to(target)
                if path == config.template_dir:
                    conflict = conflict or target.is_relative_to(resolved)
            else:
                # resolve() alone cannot detect hard links to the same file.
                conflict = target == resolved
                if not conflict:
                    try:
                        conflict = output.samefile(path)
                    except FileNotFoundError:
                        continue
            if conflict:
                raise TargetConflictOrLockedError(
                    f"Output '{output}' overlaps input '{path}'. Choose a separate destination.",
                    error_code="OUTPUT_OVERLAPS_INPUT",
                )
    except (OSError, RuntimeError) as exc:
        raise TargetConflictOrLockedError(
            f"Cannot verify output location '{output}': {exc}",
            error_code="OUTPUT_PATH_CHECK_FAILED",
        ) from exc

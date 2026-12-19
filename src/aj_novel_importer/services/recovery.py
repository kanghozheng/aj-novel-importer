"""Stage-Verify-Backup-Commit transaction state machine and rollback recovery."""

from __future__ import annotations

import hashlib
import json
import shutil
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Final

from aj_novel_importer.adapters.base import resolve_safe_relative_path
from aj_novel_importer.contracts import DiagnosticIssue
from aj_novel_importer.exceptions import (
    IntegrityFailedError,
    TargetConflictOrLockedError,
)

DEFAULT_WIN_LOCK_RETRY_DELAYS: Final[tuple[float, ...]] = (0.1, 0.3, 0.9)


def check_target_writable(target_dir: Path, *, force: bool) -> None:
    """Validate that ``target_dir`` does not conflict unless ``--force`` is granted."""
    if not target_dir.exists():
        return
    if target_dir.is_file():
        raise TargetConflictOrLockedError(
            f"Target output path exists as a regular file: {target_dir}",
            error_code="TARGET_IS_FILE",
        )
    if not force:
        raise TargetConflictOrLockedError(
            f"Target directory '{target_dir}' already exists. Pass --force to safely "
            "back up and replace it.",
            error_code="TARGET_ALREADY_EXISTS",
        )


def _compute_disk_sha256_and_size(path: Path) -> tuple[int, str]:
    hasher = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65_536)
            if not chunk:
                break
            size += len(chunk)
            hasher.update(chunk)
    return (size, hasher.hexdigest())


def _safe_rmtree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def rename_directory_with_retry(
    src: Path,
    dst: Path,
    *,
    retry_delays: tuple[float, ...] = DEFAULT_WIN_LOCK_RETRY_DELAYS,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> None:
    """Rename a directory on the same volume with bounded backoff for Windows handle locks."""
    attempts = len(retry_delays) + 1
    for attempt_idx in range(attempts):
        try:
            src.replace(dst)
            return
        except PermissionError as exc:
            if attempt_idx < len(retry_delays):
                sleep_fn(retry_delays[attempt_idx])
                continue
            raise TargetConflictOrLockedError(
                f"Directory rename '{src.name}' -> '{dst.name}' blocked by OS file lock "
                f"after {attempts} attempts ({exc}). Please close editors or terminals "
                "holding files inside the target directory.",
                error_code="DIRECTORY_LOCKED_PERMISSION_ERROR",
            ) from exc
        except OSError as exc:
            raise TargetConflictOrLockedError(
                f"Filesystem error while switching '{src.name}' -> '{dst.name}': {exc}",
                error_code="DIRECTORY_SWITCH_OS_ERROR",
            ) from exc


class StagingTransaction:
    """Context-managed atomic directory publisher: Stage -> Verify -> Backup -> Commit."""

    def __init__(
        self,
        target_dir: Path,
        *,
        force: bool = False,
        retry_delays: tuple[float, ...] = DEFAULT_WIN_LOCK_RETRY_DELAYS,
        sleep_fn: Callable[[float], None] = time.sleep,
        rename_fn: Callable[[Path, Path], None] | None = None,
    ) -> None:
        self.target_dir = target_dir.resolve()
        self.force = force
        self.retry_delays = retry_delays
        self.sleep_fn = sleep_fn
        self._custom_rename_fn = rename_fn

        ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        self.tx_id = f"{ts}_{uuid.uuid4().hex[:8]}"
        parent = self.target_dir.parent
        self.staging_dir = parent / f".aj_staging_{self.tx_id}"
        self.backup_dir = parent / f".aj_backup_{self.tx_id}"
        self.journal_path = parent / f".aj_recovery_{self.tx_id}.json"
        self._committed = False

    def __enter__(self) -> StagingTransaction:
        check_target_writable(self.target_dir, force=self.force)
        self.target_dir.parent.mkdir(parents=True, exist_ok=True)
        self.staging_dir.mkdir(parents=False, exist_ok=False)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if not self._committed:
            _safe_rmtree(self.staging_dir)

    def _do_rename(self, src: Path, dst: Path) -> None:
        if self._custom_rename_fn is not None:
            self._custom_rename_fn(src, dst)
            return
        rename_directory_with_retry(
            src,
            dst,
            retry_delays=self.retry_delays,
            sleep_fn=self.sleep_fn,
        )

    def _write_journal(self, phase: str) -> None:
        payload = {
            "tx_id": self.tx_id,
            "updated_at_utc": datetime.now(UTC).isoformat(),
            "target_dir": str(self.target_dir),
            "staging_dir": str(self.staging_dir),
            "backup_dir": str(self.backup_dir),
            "phase": phase,
        }
        self.journal_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def verify_staged_files(
        self,
        expected_files: Mapping[str, tuple[int, str]],
    ) -> None:
        """Re-read every staged evidence file from disk to confirm size & SHA-256."""
        for rel_path, (expected_size, expected_sha) in expected_files.items():
            staged_file = resolve_safe_relative_path(self.staging_dir, rel_path)
            if not staged_file.exists() or not staged_file.is_file():
                raise IntegrityFailedError(
                    f"Post-write verification failed: missing staged file '{rel_path}'.",
                    error_code="STAGED_FILE_MISSING",
                )
            actual_size, actual_sha = _compute_disk_sha256_and_size(staged_file)
            if actual_size != expected_size or actual_sha != expected_sha:
                raise IntegrityFailedError(
                    f"Post-write readback hash mismatch on '{rel_path}': "
                    f"expected ({expected_size}B, {expected_sha[:12]}..), "
                    f"got ({actual_size}B, {actual_sha[:12]}..).",
                    error_code="POST_WRITE_HASH_MISMATCH",
                )

    def commit(self) -> None:
        """Atomically promote ``staging_dir`` to ``target_dir`` with backup rollback."""
        check_target_writable(self.target_dir, force=self.force)

        if not self.target_dir.exists():
            self._do_rename(self.staging_dir, self.target_dir)
            self._committed = True
            return

        # Existing target under --force: write journal -> move old to backup -> move staging in
        self._write_journal("BACKUP_PENDING")
        try:
            self._do_rename(self.target_dir, self.backup_dir)
        except BaseException:
            if self.journal_path.exists():
                self.journal_path.unlink(missing_ok=True)
            raise

        self._write_journal("COMMIT_PENDING")
        try:
            self._do_rename(self.staging_dir, self.target_dir)
        except BaseException:
            # Compensating rollback: restore backup back to target_dir
            restore_succeeded = False
            if self.backup_dir.exists() and not self.target_dir.exists():
                try:
                    rename_directory_with_retry(
                        self.backup_dir,
                        self.target_dir,
                        retry_delays=self.retry_delays,
                        sleep_fn=self.sleep_fn,
                    )
                    restore_succeeded = True
                except Exception:
                    restore_succeeded = False

            _safe_rmtree(self.staging_dir)
            if restore_succeeded and self.journal_path.exists():
                self.journal_path.unlink(missing_ok=True)
            raise

        self._committed = True
        _safe_rmtree(self.backup_dir)
        if self.journal_path.exists():
            self.journal_path.unlink(missing_ok=True)


def inspect_recovery_artifacts(project_dir: Path) -> list[DiagnosticIssue]:
    """Scan parent directory for leftover crash journals or uncleaned backups."""
    resolved = project_dir.resolve()
    parent = resolved.parent
    if not parent.exists():
        return []

    issues: list[DiagnosticIssue] = []
    for journal in sorted(parent.glob(".aj_recovery_*.json")):
        try:
            data = json.loads(journal.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            issues.append(
                DiagnosticIssue(
                    code="CORRUPT_RECOVERY_JOURNAL",
                    severity="warning",
                    message=f"Found unreadable recovery journal '{journal.name}' in parent dir.",
                )
            )
            continue

        recorded_target = data.get("target_dir")
        if recorded_target is None or Path(str(recorded_target)).resolve() == resolved:
            phase = data.get("phase", "UNKNOWN")
            backup = data.get("backup_dir", "")
            issues.append(
                DiagnosticIssue(
                    code="UNFINISHED_RECOVERY_JOURNAL",
                    severity="warning",
                    message=(
                        f"Detected interrupted transaction journal '{journal.name}' "
                        f"(phase={phase}, backup='{backup}'). Verify backup before deleting."
                    ),
                )
            )

    return issues


__all__ = [
    "DEFAULT_WIN_LOCK_RETRY_DELAYS",
    "StagingTransaction",
    "check_target_writable",
    "inspect_recovery_artifacts",
    "rename_directory_with_retry",
]

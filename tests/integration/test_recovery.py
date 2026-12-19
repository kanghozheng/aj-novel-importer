"""Integration tests for Stage-Verify-Backup-Commit recovery and fault-injection rollback."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from aj_novel_importer.adapters.aj_novel import AjNovelProjectAdapter
from aj_novel_importer.cli import run_cli
from aj_novel_importer.config import ImportConfig
from aj_novel_importer.exceptions import (
    EXIT_OK,
    EXIT_OK_WITH_WARNINGS,
    EXIT_TARGET_CONFLICT_OR_LOCKED,
    TargetConflictOrLockedError,
)
from aj_novel_importer.services import StagingTransaction, check_project, import_project

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


def _snapshot_tree_hashes(root: Path) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    for item in sorted(root.rglob("*")):
        if item.is_file():
            rel = item.relative_to(root).as_posix()
            snapshot[rel] = hashlib.sha256(item.read_bytes()).hexdigest()
    return snapshot


def test_fault_injection_mid_stage_write_cleans_staging_and_preserves_old_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src_v1 = FIXTURES_DIR / "sample_two_volume_novel.txt"
    target_dir = tmp_path / "live_project"

    # 1. Establish baseline v1 project
    import_project(ImportConfig(source_path=src_v1, output_dir=target_dir))
    v1_hashes = _snapshot_tree_hashes(target_dir)
    assert len(v1_hashes) >= 6

    # 2. Inject OSError when writing the 2nd chapter during --force re-import
    src_v2 = tmp_path / "v2_novel.txt"
    src_v2.write_text(
        "第一章 新版首章\n全新内容甲。\n\n第二章 新版次章\n全新内容乙。\n\n第三章 新版三章\n丙。\n",
        encoding="utf-8",
    )

    orig_write = AjNovelProjectAdapter.write_chapter_evidence
    call_counter = 0

    def _failing_write(
        self: AjNovelProjectAdapter,
        target_root: Path,
        rel_path: str,
        utf8_bytes: bytes,
    ) -> Path:
        nonlocal call_counter
        call_counter += 1
        if call_counter == 2:
            raise OSError("Simulated mid-import disk write failure")
        return orig_write(self, target_root, rel_path, utf8_bytes)

    monkeypatch.setattr(AjNovelProjectAdapter, "write_chapter_evidence", _failing_write)

    with pytest.raises(OSError, match="Simulated mid-import disk write failure"):
        import_project(ImportConfig(source_path=src_v2, output_dir=target_dir, force=True))

    # Assert zero leftover staging garbage and 100% intact v1 project files
    assert list(tmp_path.glob(".aj_staging_*")) == []
    assert list(tmp_path.glob(".aj_backup_*")) == []
    assert _snapshot_tree_hashes(target_dir) == v1_hashes


def test_fault_injection_commit_permission_error_triggers_compensating_backup_restore(
    tmp_path: Path,
) -> None:
    target_dir = tmp_path / "locked_project"
    target_dir.mkdir()
    (target_dir / "original.txt").write_text("v1 precious data", encoding="utf-8")
    v1_hashes = _snapshot_tree_hashes(target_dir)

    rename_calls = 0

    def _simulated_win_lock_on_commit(src: Path, dst: Path) -> None:
        nonlocal rename_calls
        rename_calls += 1
        if rename_calls == 1:
            # Step 1 (target -> backup) succeeds
            src.replace(dst)
            return
        # Step 2 (staging -> target) hits Windows PermissionError (WinError 32)
        raise TargetConflictOrLockedError(
            "Simulated WinError 32 lock during staging->target promotion",
            error_code="DIRECTORY_LOCKED_PERMISSION_ERROR",
        )

    def _attempt_locked_commit() -> None:
        with StagingTransaction(
            target_dir,
            force=True,
            retry_delays=(0.001, 0.001),
            rename_fn=_simulated_win_lock_on_commit,
        ) as tx:
            (tx.staging_dir / "new.txt").write_text("v2 data", encoding="utf-8")
            tx.commit()

    with pytest.raises(TargetConflictOrLockedError) as exc_info:
        _attempt_locked_commit()

    assert exc_info.value.exit_code == EXIT_TARGET_CONFLICT_OR_LOCKED
    assert list(tmp_path.glob(".aj_staging_*")) == []
    assert list(tmp_path.glob(".aj_backup_*")) == []
    assert list(tmp_path.glob(".aj_recovery_*.json")) == []
    assert _snapshot_tree_hashes(target_dir) == v1_hashes


def test_transient_windows_permission_error_recovers_via_bounded_backoff_and_crash_journal_audit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = FIXTURES_DIR / "sample_two_volume_novel.txt"
    proj_dir = tmp_path / "backoff_proj"
    import_project(ImportConfig(source_path=src, output_dir=proj_dir))

    # Simulate transient PermissionError on first 2 Path.replace calls, succeeding on 3rd
    orig_replace = Path.replace
    attempts = 0

    def _flaky_replace(self: Path, target: Path) -> Path:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            raise PermissionError("WinError 5: transient antivirus scan lock")
        return orig_replace(self, target)

    monkeypatch.setattr(Path, "replace", _flaky_replace)

    with StagingTransaction(
        proj_dir,
        force=True,
        retry_delays=(0.001, 0.002, 0.004),
    ) as tx:
        (tx.staging_dir / "ok.txt").write_text("recovered", encoding="utf-8")
        tx.commit()

    monkeypatch.undo()
    assert (proj_dir / "ok.txt").read_text(encoding="utf-8") == "recovered"

    # Re-import clean project and simulate a leftover crash journal in parent directory
    clean_proj = tmp_path / "audited_proj"
    import_project(ImportConfig(source_path=src, output_dir=clean_proj))
    fake_journal = tmp_path / ".aj_recovery_crashed123.json"
    fake_journal.write_text(
        json.dumps(
            {
                "tx_id": "crashed123",
                "target_dir": str(clean_proj.resolve()),
                "phase": "COMMIT_PENDING",
                "backup_dir": str(tmp_path / ".aj_backup_crashed123"),
            }
        ),
        encoding="utf-8",
    )

    chk = check_project(clean_proj)
    assert len(chk.recovery_issues) == 1
    assert chk.recovery_issues[0].code == "UNFINISHED_RECOVERY_JOURNAL"
    assert run_cli(["check", str(clean_proj)]) == EXIT_OK
    assert run_cli(["check", str(clean_proj), "--strict-warnings"]) == EXIT_OK_WITH_WARNINGS

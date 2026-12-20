from pathlib import Path

import pytest

from aj_novel_importer.cli import run_cli
from aj_novel_importer.services.recovery import StagingTransaction


def test_journal_failure_and_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = Path(__file__).resolve().parents[1] / "fixtures/sample_two_volume_novel.txt"
    out = tmp_path / "book"
    cmd = ["import", "--source", str(src), "--output", str(out)]
    assert run_cli(cmd) == 0
    marker = out / "draft.md"
    marker.write_bytes(b"keep")
    with monkeypatch.context() as mp:
        original = StagingTransaction._write_journal

        def fail(tx: StagingTransaction, phase: str) -> None:
            if phase == "COMMIT_PENDING":
                raise OSError("interrupted")
            original(tx, phase)

        mp.setattr(StagingTransaction, "_write_journal", fail)
        assert run_cli([*cmd, "--force"]) != 0
    assert marker.read_bytes() == b"keep"
    with StagingTransaction(out, force=True) as tx:
        tx._write_journal("COMMIT_PENDING")
        out.rename(tx.backup_dir)
        assert run_cli(cmd) == 6
        assert run_cli(["recover", str(out)]) == 0
        assert marker.read_bytes() == b"keep"
    assert run_cli([*cmd, "--force"]) == 0
    assert (next(tmp_path.glob(".aj_backup_*")) / "draft.md").read_bytes() == b"keep"

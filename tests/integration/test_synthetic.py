import hashlib
import json
import subprocess
import sys
from pathlib import Path

from aj_novel_importer.cli import run_cli
from aj_novel_importer.services import (
    check_project,
    compute_incremental_diff,
    load_snapshots_from_project,
)

DATA = Path(__file__).resolve().parents[2] / "examples/synthetic-novel"


def hashes(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def command(source: Path, target: Path) -> list[str]:
    args = ["import", "--source", str(source), "--output", str(target)]
    for f in ["过时大纲.md", "废稿.md", "人物卡.txt", "旧线索.yaml", "旧线索.json"]:
        args += ["--materials", str(DATA / f)]
    return [
        *args,
        "--material-type",
        "过时大纲.md=outline",
        "--material-type",
        "人物卡.txt=character_sheet",
        "--outline-status",
        "partial",
    ]


def test_real_process_crash(tmp_path: Path) -> None:
    book = tmp_path / "book"
    args = command(DATA / "借潮簿.txt", book)
    assert run_cli(args) == 0
    before = hashes(book)
    code = """
import os,sys
from aj_novel_importer.services.recovery import StagingTransaction
from aj_novel_importer.cli import run_cli
write=StagingTransaction._write_journal
def interrupt(tx,phase):
    write(tx,phase)
    if phase=='COMMIT_PENDING':
        os._exit(77)
StagingTransaction._write_journal=interrupt
sys.exit(run_cli(sys.argv[1:]))
"""
    child = subprocess.run([sys.executable, "-c", code, *args, "--force"], check=False)
    assert child.returncode == 77
    assert not book.exists()
    (journal,) = tmp_path.glob(".aj_recovery_*.json")
    (stage,) = tmp_path.glob(".aj_staging_*")
    (backup,) = tmp_path.glob(".aj_backup_*")
    assert json.loads(journal.read_text("utf8"))["phase"] == "COMMIT_PENDING"
    assert (stage / "import_manifest.json").is_file()
    assert hashes(backup) == before
    assert run_cli(args) == 6
    assert run_cli(["recover", str(book)]) == 0
    assert run_cli(["check", str(book)]) == 0
    assert hashes(book) == before
    assert journal.with_suffix(".resolved").exists()
    assert not journal.exists()
    assert stage.is_dir()


def test_revision(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    src = DATA / "借潮簿.txt"
    assert run_cli(command(src, a)) == 0
    before = hashes(a)
    new = tmp_path / "new.txt"
    text = src.read_text("utf8")
    new.write_text(
        (DATA / "首章修订.txt").read_text("utf8")
        + "\n"
        + text[text.index("第二章") :].strip()
        + "\n\n"
        + (DATA / "第六章.md").read_text("utf8"),
        encoding="utf8",
    )
    assert run_cli(command(new, b)) == 0
    left, right = check_project(a).manifest, check_project(b).manifest
    assert (len(left.chapters), len(right.chapters)) == (5, 6)
    assert len(left.materials) == len(right.materials) == 5
    assert right.source_metadata is not None
    diff = compute_incremental_diff(
        base_manifest=left,
        old_chapters=load_snapshots_from_project(a, left),
        new_chapters=load_snapshots_from_project(b, right),
        new_materials=right.materials,
        new_source_sha256=right.source_metadata.source_sha256,
    )
    assert [x.diff_status for x in diff.chapter_diffs] == json.loads(
        (DATA / "expected.json").read_text("utf8")
    )["delta"]
    assert not diff.has_ambiguous_chapters
    assert hashes(a) == before


def test_writing_protection(tmp_path: Path) -> None:
    out = tmp_path / "book"
    args = command(DATA / "借潮簿.txt", out)
    assert run_cli(args) == 0
    (out / "待确认").mkdir(exist_ok=True)
    (out / "待确认/稿件.md").write_text("保留", encoding="utf8")
    before = hashes(out)
    assert run_cli([*args, "--force"]) == 6
    assert hashes(out) == before

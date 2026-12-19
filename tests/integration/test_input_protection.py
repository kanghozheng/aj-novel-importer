"""Inputs must survive report writes and forced directory replacement."""

from pathlib import Path

import pytest

from aj_novel_importer.cli import run_cli
from aj_novel_importer.config import ImportConfig
from aj_novel_importer.exceptions import EXIT_TARGET_CONFLICT_OR_LOCKED, TargetConflictOrLockedError
from aj_novel_importer.services import import_project

NOVEL = (
    Path(__file__).resolve().parents[1] / "fixtures" / "sample_two_volume_novel.txt"
).read_bytes()


@pytest.mark.parametrize("alias", ["same", "relative", "hardlink", "symlink", "material"])
def test_preview_preserves_inputs(
    tmp_path: Path, alias: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "book.txt"
    src.write_bytes(NOVEL)
    report = src
    args = ["preview", "--source", str(src)]
    if alias == "relative":
        monkeypatch.chdir(tmp_path)
        report = Path("book.txt")
    elif alias == "hardlink":
        report = tmp_path / "report.json"
        report.hardlink_to(src)
    elif alias == "symlink":
        report = tmp_path / "link.json"
        try:
            report.symlink_to(src)
        except OSError as exc:
            pytest.skip(f"Symlinks unavailable: {exc}")
    elif alias == "material":
        report = tmp_path / "notes.md"
        report.write_bytes(b"Author notes")
        args.extend(["--materials", str(report)])
    before = report.read_bytes()
    code = run_cli([*args, "--report-out", str(report)])
    assert report.read_bytes() == before
    assert src.read_bytes() == NOVEL
    assert code == EXIT_TARGET_CONFLICT_OR_LOCKED


@pytest.mark.parametrize("dry_run", [False, True])
def test_force_cannot_replace_source_ancestor(tmp_path: Path, dry_run: bool) -> None:
    output = tmp_path / "project"
    src = output / "originals" / "book.txt"
    src.parent.mkdir(parents=True)
    src.write_bytes(NOVEL)
    args = ["import", "--source", str(src), "--output", str(output), "--force"]
    if dry_run:
        args.append("--dry-run")
    code = run_cli(args)
    assert src.is_file()
    assert src.read_bytes() == NOVEL
    assert code == EXIT_TARGET_CONFLICT_OR_LOCKED
    assert list(tmp_path.iterdir()) == [output]
    assert list(output.iterdir()) == [src.parent]


@pytest.mark.parametrize(
    "kind", ["material", "rules", "corrections", "template", "inside_template"]
)
def test_service_rejects_auxiliary_input_overlap(tmp_path: Path, kind: str) -> None:
    src = tmp_path / "book.txt"
    src.write_bytes(NOVEL)
    folder = tmp_path / "data"
    folder.mkdir()
    protected = folder / "notes.json"
    protected.write_bytes(b"{}")
    config = ImportConfig(
        source_path=src,
        output_dir=folder / "new" if kind == "inside_template" else folder,
        force=True,
        material_paths=[protected] if kind == "material" else [],
        rules_path=protected if kind == "rules" else None,
        corrections_path=protected if kind == "corrections" else None,
        template_dir=folder if kind in {"template", "inside_template"} else None,
    )
    with pytest.raises(TargetConflictOrLockedError, match="overlaps"):
        import_project(config)
    assert protected.read_bytes() == b"{}"
    assert list(folder.iterdir()) == [protected]
    assert not list(tmp_path.glob(".aj_*"))


def test_unrelated_existing_report_can_be_refreshed(tmp_path: Path) -> None:
    src = tmp_path / "book.txt"
    src.write_bytes(NOVEL)
    report = tmp_path / "book.txt.json"
    report.write_bytes(b"old")
    assert run_cli(["preview", "--source", str(src), "--report-out", str(report)]) == 0
    assert b"schema_version" in report.read_bytes()
    assert src.read_bytes() == NOVEL

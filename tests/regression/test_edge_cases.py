"""Regression tests: empty/BOM-only files, giant single lines, and 1,000+ bucket partitioning."""

from __future__ import annotations

from pathlib import Path

from aj_novel_importer.config import ImportConfig
from aj_novel_importer.services import check_project, import_project


def test_empty_file_and_bom_only_file_import_and_check_cleanly(tmp_path: Path) -> None:
    empty_file = tmp_path / "empty.txt"
    empty_file.write_bytes(b"")

    out_empty = tmp_path / "proj_empty"
    res_empty = import_project(ImportConfig(source_path=empty_file, output_dir=out_empty))
    assert res_empty.manifest.chapters == []
    assert res_empty.manifest.integrity_report is not None
    assert res_empty.manifest.integrity_report.byte_coverage_complete is True
    assert check_project(out_empty).verified_chapter_count == 0

    bom_ws_file = tmp_path / "bom_whitespace.txt"
    bom_ws_file.write_bytes(b"\xef\xbb\xbf   \r\n\r\n\t\n")

    out_bom = tmp_path / "proj_bom_ws"
    res_bom = import_project(ImportConfig(source_path=bom_ws_file, output_dir=out_bom))
    assert res_bom.manifest.chapters == []
    assert res_bom.manifest.integrity_report is not None
    assert res_bom.manifest.integrity_report.front_matter_bytes == bom_ws_file.stat().st_size
    assert res_bom.manifest.integrity_report.unassigned_gap_bytes == 0
    assert check_project(out_bom).verified_chapter_count == 0


def test_giant_single_line_without_newlines_crosses_multiple_64kb_chunks(
    tmp_path: Path,
) -> None:
    """A 90,000-character line (~270 KB UTF-8, > 4 chunks) with zero newlines must conserve 100%."""
    giant_line = "第一章 无换行长卷\n" + ("苍茫大地剑气纵横万里长空。" * 7_500)
    src = tmp_path / "giant_line.txt"
    src.write_bytes(giant_line.encode("utf-8"))
    assert src.stat().st_size > 65_536 * 4

    out_dir = tmp_path / "proj_giant_line"
    res = import_project(ImportConfig(source_path=src, output_dir=out_dir))
    assert len(res.manifest.chapters) == 1
    assert res.manifest.batch_plans[0].is_oversized_single_chapter is True
    assert res.manifest.integrity_report is not None
    assert res.manifest.integrity_report.content_conservation_verified is True
    assert check_project(out_dir).verified_chapter_count == 1


def test_over_1000_flat_chapters_automatically_trigger_bucket_partitioned_directories(
    tmp_path: Path,
) -> None:
    """1,050 volume-less chapters must partition into part_0001_0500 / 0501_1000 / 1001_1500."""
    src = tmp_path / "many_chapters.txt"
    content = "\n".join(
        f"第{idx}章 短章测试_{idx}\n这是第{idx}章的简短正文。\n" for idx in range(1, 1051)
    )
    src.write_text(content, encoding="utf-8")

    out_dir = tmp_path / "proj_1050"
    res = import_project(ImportConfig(source_path=src, output_dir=out_dir))
    mf = res.manifest

    assert mf.capacity_report.storage_layout == "bucket_partitioned"
    assert len(mf.chapters) == 1050
    assert (out_dir / "正文" / "part_0001_0500").is_dir()
    assert (out_dir / "正文" / "part_0501_1000").is_dir()
    assert (out_dir / "正文" / "part_1001_1500").is_dir()
    assert check_project(out_dir).verified_chapter_count == 1050

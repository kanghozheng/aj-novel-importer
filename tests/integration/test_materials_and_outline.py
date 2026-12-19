"""Integration tests for multi-material deduplication, outline modes, and independent hashes."""

from __future__ import annotations

from pathlib import Path

from aj_novel_importer.config import ImportConfig
from aj_novel_importer.services import check_project, import_project

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


def test_materials_deduplication_and_four_outline_handover_modes(tmp_path: Path) -> None:
    src = FIXTURES_DIR / "sample_two_volume_novel.txt"
    mat_dir = tmp_path / "materials_pool"
    mat_dir.mkdir()

    outline_bytes = (FIXTURES_DIR / "sample_outline.md").read_bytes()
    (mat_dir / "大纲_主文件.md").write_bytes(outline_bytes)
    (mat_dir / "大纲_备份1.md").write_bytes(outline_bytes)
    (mat_dir / "大纲_备份2.md").write_bytes(outline_bytes)
    (mat_dir / "九州世界设定.yaml").write_bytes(
        (FIXTURES_DIR / "sample_worldbuilding.yaml").read_bytes()
    )

    # 1. Partial outline mode with multi-volume coverage & 3-copy deduplication
    partial_dir = tmp_path / "proj_partial"
    res_partial = import_project(
        ImportConfig(
            source_path=src,
            output_dir=partial_dir,
            material_paths=[mat_dir],
            confirmed_material_types={"大纲_主文件.md": "outline"},
            outline_status="partial",
        )
    )
    mf_p = res_partial.manifest
    assert mf_p.outline_status.status == "partial"
    assert mf_p.outline_status.handover_mode == "hybrid_reconstruct_and_align"
    assert len(mf_p.outline_status.volume_coverage) == 2

    statuses = [m.import_status for m in mf_p.materials]
    assert statuses.count("imported") == 2  # 1 unique outline + 1 yaml
    assert statuses.count("deduplicated_alias") == 2
    physical_files = list((partial_dir / "project_materials").glob("*"))
    assert len(physical_files) == 2

    # Unconfirmed YAML keeps material_type == 'unconfirmed' despite filename '九州世界设定'
    by_fname = {m.original_filename: m for m in mf_p.materials}
    assert by_fname["九州世界设定.yaml"].inferred_type_hint == "worldbuilding"
    assert by_fname["九州世界设定.yaml"].user_confirmed_type is False
    assert by_fname["九州世界设定.yaml"].material_type == "unconfirmed"
    assert check_project(partial_dir).verified_material_count == 4

    # 2. Complete outline mode -> align_audit
    res_complete = import_project(
        ImportConfig(
            source_path=src,
            output_dir=tmp_path / "proj_complete",
            material_paths=[mat_dir / "大纲_主文件.md"],
            default_confirmed_material_type="outline",
            outline_status="complete",
        )
    )
    assert res_complete.manifest.outline_status.handover_mode == "align_audit"

    # 3. No outline mode -> reverse_archiving with strict_history_plan_separation
    res_none = import_project(
        ImportConfig(
            source_path=src,
            output_dir=tmp_path / "proj_none",
            outline_status="none",
        )
    )
    assert res_none.manifest.outline_status.status == "none"
    assert res_none.manifest.outline_status.handover_mode == "reverse_archiving"
    assert res_none.manifest.outline_status.strict_history_plan_separation is True

    # 4. Pure outline / materials-only bootstrap (no narrative --source)
    pure_mat_dir = tmp_path / "proj_outline_only"
    res_pure = import_project(
        ImportConfig(
            source_path=None,
            output_dir=pure_mat_dir,
            material_paths=[mat_dir / "大纲_主文件.md"],
            default_confirmed_material_type="outline",
            outline_status="complete",
        )
    )
    assert res_pure.manifest.source_metadata is None
    assert res_pure.manifest.chapters == []
    assert res_pure.manifest.outline_status.handover_mode == "outline_only_bootstrap"
    assert check_project(pure_mat_dir).verified_material_count == 1


def test_independent_fingerprints_when_updating_outline_vs_single_chapter(
    tmp_path: Path,
) -> None:
    novel_file = tmp_path / "book.txt"
    novel_file.write_text(
        "第一章 初见\n春风吹拂着柳枝。\n\n第二章 远行\n骏马疾驰在草原。\n",
        encoding="utf-8",
    )
    outline_file = tmp_path / "outline.md"
    outline_file.write_text("# 大纲 v1\n初见与远行。\n", encoding="utf-8")

    r1 = import_project(
        ImportConfig(
            source_path=novel_file,
            output_dir=tmp_path / "run1",
            material_paths=[outline_file],
            default_confirmed_material_type="outline",
            outline_status="complete",
        )
    ).manifest

    # Update ONLY outline -> chapter normalized_sha256 and batch_fingerprint MUST NOT change
    outline_file.write_text("# 大纲 v2\n新增第三章伏笔规划。\n", encoding="utf-8")
    r2 = import_project(
        ImportConfig(
            source_path=novel_file,
            output_dir=tmp_path / "run2",
            material_paths=[outline_file],
            default_confirmed_material_type="outline",
            outline_status="complete",
        )
    ).manifest

    assert r1.materials[0].source_sha256 != r2.materials[0].source_sha256
    assert [c.normalized_sha256 for c in r1.chapters] == [c.normalized_sha256 for c in r2.chapters]
    assert [b.batch_fingerprint for b in r1.batch_plans] == [
        b.batch_fingerprint for b in r2.batch_plans
    ]

    # Update ONLY Chapter 2 -> Chapter 1 normalized_sha256 and outline hash MUST NOT change
    novel_file.write_text(
        "第一章 初见\n春风吹拂着柳枝。\n\n第二章 远行\n骏马疾驰在辽阔无垠的草原。\n",
        encoding="utf-8",
    )
    r3 = import_project(
        ImportConfig(
            source_path=novel_file,
            output_dir=tmp_path / "run3",
            material_paths=[outline_file],
            default_confirmed_material_type="outline",
            outline_status="complete",
        )
    ).manifest

    assert r2.materials[0].source_sha256 == r3.materials[0].source_sha256
    assert r2.chapters[0].normalized_sha256 == r3.chapters[0].normalized_sha256
    assert r2.chapters[1].normalized_sha256 != r3.chapters[1].normalized_sha256

"""Unit tests for auxiliary materials scanning, SHA-256 deduplication, and anti-assumption."""

from __future__ import annotations

from pathlib import Path

import yaml

from aj_novel_importer.core.materials import scan_project_materials


def _yaml_safe_validator(content: str) -> None:
    yaml.safe_load(content)


def test_materials_deduplication_and_no_heuristic_as_fact(tmp_path: Path) -> None:
    mat_dir = tmp_path / "inputs"
    mat_dir.mkdir()

    outline_content = "# 全书主线大纲\n第一卷：起于微末。\n".encode()
    (mat_dir / "01_全书总大纲.md").write_bytes(outline_content)
    (mat_dir / "02_全书总大纲_副本备份.md").write_bytes(outline_content)
    (mat_dir / "03_人物设定卡.json").write_text('{"protagonist": "林渊"}', encoding="utf-8")
    (mat_dir / "04_体系规则.yaml").write_text("realms:\n  - 炼气\n  - 筑基\n", encoding="utf-8")
    (mat_dir / "05_参考资料.pdf").write_bytes(b"%PDF-1.4 fake binary")

    scanned = scan_project_materials(
        [mat_dir],
        confirmed_types={"03_人物设定卡.json": "character_sheet"},
        yaml_validator=_yaml_safe_validator,
    )
    assert len(scanned) == 5
    by_name = {item.original_filename: item for item in scanned}

    # 1. Unconfirmed outline keeps material_type == 'unconfirmed', hint in inferred_type_hint
    m1 = by_name["01_全书总大纲.md"]
    assert m1.import_status == "imported"
    assert m1.inferred_type_hint == "outline"
    assert m1.user_confirmed_type is False
    assert m1.material_type == "unconfirmed"
    assert m1.rel_path is not None

    # 2. Byte-identical backup is deduplicated by SHA-256
    m2 = by_name["02_全书总大纲_副本备份.md"]
    assert m2.import_status == "deduplicated_alias"
    assert m2.duplicate_of_material_id == m1.material_id
    assert m2.source_sha256 == m1.source_sha256

    # 3. Explicitly confirmed JSON material gets user_confirmed_type=True
    m3 = by_name["03_人物设定卡.json"]
    assert m3.import_status == "imported"
    assert m3.user_confirmed_type is True
    assert m3.material_type == "character_sheet"

    # 4. Valid YAML passes
    m4 = by_name["04_体系规则.yaml"]
    assert m4.import_status == "imported"

    # 5. Unsupported PDF in 1.0 is cleanly skipped without crashing
    m5 = by_name["05_参考资料.pdf"]
    assert m5.import_status == "skipped_unsupported"


def test_malformed_json_and_yaml_materials_marked_failed(tmp_path: Path) -> None:
    bad_json = tmp_path / "broken.json"
    bad_json.write_text('{"unclosed": [1, 2}', encoding="utf-8")

    bad_yaml = tmp_path / "broken.yaml"
    bad_yaml.write_text("\tleading_tab: forbidden\n", encoding="utf-8")

    scanned = scan_project_materials(
        [bad_json, bad_yaml],
        yaml_validator=_yaml_safe_validator,
    )
    assert [item.import_status for item in scanned] == ["failed", "failed"]
    assert all(item.error_message is not None for item in scanned)

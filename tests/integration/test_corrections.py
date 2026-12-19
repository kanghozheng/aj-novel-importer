"""Integration tests for JSON/YAML manual CorrectionConfig and dual-anchor safety."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

from aj_novel_importer.cli import run_cli
from aj_novel_importer.config import ImportConfig
from aj_novel_importer.exceptions import EXIT_OK, EXIT_USAGE_OR_CONFIG_ERROR
from aj_novel_importer.services import check_project, import_project


def test_all_five_correction_rule_types_apply_with_100_percent_content_conservation(
    tmp_path: Path,
) -> None:
    """Verify force, exclude, merge, synthetic split (zero text mutation), and metadata override."""
    lines = [
        "楔子前的序言说明。",  # line 1
        "",  # line 2
        "第一卷 旧卷名",  # line 3
        "第一章 开篇",  # line 4
        "开篇第一段正文。",  # line 5
        "第二章 误拆短章",  # line 6 (will be MERGED into line 4)
        "原本被拆开的下文段落。",  # line 7
        "第3章 伪标题实为碑文",  # line 8 (will be EXCLUDED as false heading)
        "碑文之后的连贯叙述。",  # line 9
        "暗夜潜行",  # line 10 (non-standard heading, will be FORCED as chapter)
        "暗夜上半章正文内容。",  # line 11
        "次日清晨阳光洒满庭院。",  # line 12 (will be SPLIT before line 12 with synthetic_title)
        "暗夜下半章被拆为独立新章。",  # line 13
    ]
    raw_bytes = ("\n".join(lines) + "\n").encode("utf-8")
    src_file = tmp_path / "to_correct.txt"
    src_file.write_bytes(raw_bytes)
    src_sha = hashlib.sha256(raw_bytes).hexdigest()

    correction_payload = {
        "schema_version": "1.0.0",
        "target_source_sha256": src_sha,
        "force_headings": [
            {
                "rule_id": "force_dark_night",
                "line_no": 10,
                "expected_line_snippet": "暗夜潜行",
                "kind": "chapter",
                "override_title": "暗夜潜行（强制提拔）",
            }
        ],
        "exclude_headings": [
            {
                "rule_id": "excl_stele",
                "line_no": 8,
                "expected_line_snippet": "第3章 伪标题实为碑文",
                "reason": "In-story stele inscription",
            }
        ],
        "merge_chapters": [
            {
                "rule_id": "merge_ch2_into_ch1",
                "into_previous_heading_line_no": 4,
                "from_heading_line_no": 6,
            }
        ],
        "split_chapters": [
            {
                "rule_id": "split_morning_scene",
                "insert_before_line_no": 12,
                "expected_line_snippet": "次日清晨阳光洒满庭院",
                "synthetic_title": "人工拆章_庭院晨光",
            }
        ],
        "metadata_overrides": [
            {
                "rule_id": "ovr_vol1_label",
                "heading_line_no": 3,
                "volume_index": 1,
                "raw_volume_label": "第一卷 修订卷名",
            },
            {
                "rule_id": "ovr_ch1_title",
                "heading_line_no": 4,
                "raw_chapter_no": "第一章",
                "clean_title": "开篇全本",
            },
        ],
    }

    yaml_corr = tmp_path / "corrections.yaml"
    yaml_corr.write_text(
        yaml.safe_dump(correction_payload, allow_unicode=True),
        encoding="utf-8",
    )

    out_dir = tmp_path / "corrected_proj"
    res = import_project(
        ImportConfig(
            source_path=src_file,
            output_dir=out_dir,
            corrections_path=yaml_corr,
        )
    )
    mf = res.manifest
    assert mf.integrity_report is not None
    assert mf.integrity_report.byte_coverage_complete is True
    assert mf.integrity_report.content_conservation_verified is True

    # Exported items: front_matter (0) + merged ch1 (1) + forced ch (2) + split ch (3)
    assert [c.seq_index for c in mf.chapters] == [0, 1, 2, 3]
    assert mf.chapters[1].clean_title == "开篇全本"
    assert mf.chapters[1].raw_volume_label == "第一卷 修订卷名"
    assert "merge_ch2_into_ch1" in mf.chapters[1].applied_correction_ids
    assert "ovr_ch1_title" in mf.chapters[1].applied_correction_ids

    ch1_body = (out_dir / mf.chapters[1].rel_path).read_text(encoding="utf-8")
    assert "第二章 误拆短章" in ch1_body
    assert "第3章 伪标题实为碑文" in ch1_body

    # Synthetic split chapter MUST NOT inject synthetic_title into exported raw text
    split_rec = mf.chapters[3]
    assert split_rec.clean_title == "人工拆章_庭院晨光"
    split_body = (out_dir / split_rec.rel_path).read_text(encoding="utf-8")
    assert "人工拆章_庭院晨光" not in split_body
    assert split_body.startswith("次日清晨阳光洒满庭院。")

    chk = check_project(out_dir)
    assert chk.verified_chapter_count == 4


def test_correction_blocks_with_exit_2_on_1_byte_source_drift_or_snippet_mismatch(
    tmp_path: Path,
) -> None:
    src = tmp_path / "drift.txt"
    src.write_text("第一章 初始\n正文内容。\n", encoding="utf-8")
    original_sha = hashlib.sha256(src.read_bytes()).hexdigest()

    json_corr = tmp_path / "corr.json"
    json_corr.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "target_source_sha256": original_sha,
                "force_headings": [
                    {
                        "rule_id": "r1",
                        "line_no": 1,
                        "expected_line_snippet": "第一章 初始",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # Mutate source by 1 byte -> target_source_sha256 mismatch -> Exit Code 2
    src.write_text("第一章 初始\n正文内容！\n", encoding="utf-8")
    code_drift = run_cli(
        [
            "preview",
            "--source",
            str(src),
            "--corrections",
            str(json_corr),
        ]
    )
    assert code_drift == EXIT_USAGE_OR_CONFIG_ERROR

    # Fix hash but put wrong expected_line_snippet -> Exit Code 2
    new_sha = hashlib.sha256(src.read_bytes()).hexdigest()
    bad_snippet_corr = tmp_path / "bad_snippet.json"
    bad_snippet_corr.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "target_source_sha256": new_sha,
                "force_headings": [
                    {
                        "rule_id": "r1",
                        "line_no": 1,
                        "expected_line_snippet": "不存在的片段文字",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert (
        run_cli(["preview", "--source", str(src), "--corrections", str(bad_snippet_corr)])
        == EXIT_USAGE_OR_CONFIG_ERROR
    )
    assert (
        run_cli(
            [
                "import",
                "--source",
                str(src),
                "--output",
                str(tmp_path / "ok_out"),
            ]
        )
        == EXIT_OK
    )

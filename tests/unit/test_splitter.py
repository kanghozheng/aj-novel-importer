"""Unit tests for the five-layer streaming chapter recognition state machine."""

from __future__ import annotations

from pathlib import Path

from aj_novel_importer.core.reader import BinaryLineStreamReader
from aj_novel_importer.core.splitter import (
    compile_custom_heading_rules,
    split_stream_pass1,
)


def test_false_positive_dialogue_and_narrative_lines_are_blocked_and_audited(
    tmp_path: Path,
) -> None:
    """Dialogue/narrative '第一章...' lines must not split chapters and must be recorded."""
    sample = (
        "作品简介：这是一部测试小说。\n\n"
        "第一卷 潜龙勿用\n\n"
        "第一章 山雨欲来\n"
        "“第一章讲的是太祖起兵的故事，”老者抚须笑道。\n"
        "第一章的内容其实早已被后人篡改得面目全非。\n"
        "少年点了点头，继续翻阅手中的残卷。\n\n"
        "第二章 故剑重逢\n"
        "风雪越下越大，客栈外传来了急促的马蹄声。\n"
    )
    fpath = tmp_path / "dialogue_trap.txt"
    fpath.write_bytes(sample.encode("utf-8"))
    plan = split_stream_pass1(BinaryLineStreamReader(fpath, encoding="utf-8"))

    kinds = [seg.owner_kind for seg in plan.segments]
    assert kinds == ["front_matter", "volume_header", "chapter_body", "chapter_body"]

    ch_titles = [seg.raw_title for seg in plan.segments if seg.owner_kind == "chapter_body"]
    assert ch_titles == ["第一章 山雨欲来", "第二章 故剑重逢"]

    # Both narrative/dialogue lines must be audited in low_confidence_candidates (zero silent drop)
    suspected_lines = {item.line_no: item for item in plan.low_confidence_candidates}
    assert 6 in suspected_lines
    assert "WRAPPED_IN_QUOTES" in suspected_lines[6].rejection_reasons
    assert 7 in suspected_lines
    assert "NARRATIVE_CONTINUATION_WITHOUT_SEPARATOR" in suspected_lines[7].rejection_reasons


def test_leading_toc_cluster_is_demoted_to_front_matter(tmp_path: Path) -> None:
    """A contiguous block of >= 5 bare heading lines at top of file is demoted as TOC."""
    toc_block = "\n".join(f"第{i}章 目录标题{i}" for i in range(1, 9))
    real_body_1 = "正文第一段内容，描写主角初入山门的详细经过。" * 25
    real_body_2 = "正文第二段内容，描写山门大比的风云变幻。" * 25
    sample = (
        f"《测试长篇》目录\n{toc_block}\n\n"
        f"第1章 目录标题1\n{real_body_1}\n\n"
        f"第2章 目录标题2\n{real_body_2}\n"
    )
    fpath = tmp_path / "with_toc.txt"
    fpath.write_bytes(sample.encode("utf-8"))
    plan = split_stream_pass1(BinaryLineStreamReader(fpath, encoding="utf-8"))

    chapter_segs = [s for s in plan.segments if s.owner_kind == "chapter_body"]
    assert len(chapter_segs) == 2
    assert plan.segments[0].owner_kind == "front_matter"
    diag_codes = {d.code for d in plan.diagnostics}
    assert "TOC_CLUSTER_DEMOTED" in diag_codes


def test_oversized_front_matter_without_headings_emits_warning(tmp_path: Path) -> None:
    fpath = tmp_path / "no_headings.txt"
    fpath.write_bytes(("这是一段没有任何章节标题的超长散文文本。\n" * 600).encode("utf-8"))

    plan = split_stream_pass1(BinaryLineStreamReader(fpath, encoding="utf-8"))
    assert len(plan.segments) == 1
    assert plan.segments[0].owner_kind == "front_matter"
    assert any(d.code == "OVERSIZED_FRONT_MATTER_POSSIBLE_RULE_MISS" for d in plan.diagnostics)


def test_custom_heading_rules_support_non_standard_markers(tmp_path: Path) -> None:
    sample = "【壹】雪夜访客\n正文甲。\n\n【贰】孤舟远影\n正文乙。\n"
    fpath = tmp_path / "custom_markers.txt"
    fpath.write_bytes(sample.encode("utf-8"))

    custom = compile_custom_heading_rules(
        [
            {
                "name": "bracket_cn",
                "kind": "chapter",
                "pattern": r"^\s*(【[壹贰叁肆伍]】)\s*(.*)$",
                "base_score": 0.90,
            }
        ]
    )
    plan = split_stream_pass1(
        BinaryLineStreamReader(fpath, encoding="utf-8"),
        custom_rules=custom,
    )
    chapters = [s for s in plan.segments if s.owner_kind == "chapter_body"]
    assert len(chapters) == 2
    assert [c.clean_title for c in chapters] == ["雪夜访客", "孤舟远影"]

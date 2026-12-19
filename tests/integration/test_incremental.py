"""Integration tests for 200-chapter multi-feature incremental diff and prefilter guard."""

from __future__ import annotations

from pathlib import Path

from aj_novel_importer.analysis.fingerprint import compute_normalized_sha256
from aj_novel_importer.config import ImportConfig
from aj_novel_importer.services import (
    ChapterContentSnapshot,
    compute_incremental_diff,
    import_project,
    load_snapshots_from_project,
)

_CHAR_POOL = (
    "天地玄黄宇宙洪荒日月盈昃辰宿列张寒来暑往秋收冬藏闰余成岁律吕调阳"
    "云腾致雨露结为霜金生丽水玉出昆冈剑号巨阙珠称夜光果珍李柰菜重芥姜"
    "海咸河淡鳞潜羽翔龙师火帝鸟官人皇始制文字乃服衣裳推位让国有虞陶唐"
    "吊民伐罪周发殷汤坐朝问道垂拱平章爱育黎首臣伏戎羌遐迩一体率宾归王"
    "鸣凤在竹白驹食场化被草木赖及万方盖此身发四大五常恭惟鞠养岂敢毁伤"
    "女慕贞洁男效才良知过必改得能莫忘罔谈彼短靡恃己长信使可覆器欲难量"
)


def _chapter_body(idx: int) -> str:
    """Generate distinct deterministic narrative text per chapter to mimic real novel diversity."""
    pool_len = len(_CHAR_POOL)
    step = (idx * 7) % 23 + 3
    offset = (idx * 31) % pool_len
    distinct_sents: list[str] = []
    for s in range(6):
        start = (offset + s * 13) % pool_len
        chunk = "".join(_CHAR_POOL[(start + k * step) % pool_len] for k in range(20))
        distinct_sents.append(chunk)
    return (
        f"第{idx}节：{distinct_sents[0]}，{distinct_sents[1]}。"
        f"{distinct_sents[2]}，剑法切磋与阵法推演细节，{distinct_sents[3]}。"
        f"{distinct_sents[4]}，{distinct_sents[5]}。"
    )


def test_200_chapter_mid_insertion_renumbering_edit_rename_delete_and_split_ambiguity(
    tmp_path: Path,
) -> None:
    """Verify mid-book insertion does NOT cause renumbering avalanche across 200 chapters."""
    v1_chapters: list[str] = []
    for i in range(1, 201):
        v1_chapters.append(f"第{i}章 秘境探幽_{i}\n{_chapter_body(i)}\n")

    v1_src = tmp_path / "novel_200_v1.txt"
    v1_src.write_text("\n".join(v1_chapters), encoding="utf-8")
    v1_mat = tmp_path / "outline.md"
    v1_mat.write_text("# 初版大纲\n200章规划。\n", encoding="utf-8")

    v1_proj = tmp_path / "proj_v1"
    v1_res = import_project(
        ImportConfig(
            source_path=v1_src,
            output_dir=v1_proj,
            material_paths=[v1_mat],
            default_confirmed_material_type="outline",
            outline_status="complete",
        )
    )
    old_snaps = load_snapshots_from_project(v1_proj, v1_res.manifest)
    assert len(old_snaps) == 200

    # Construct v2 with realistic author operations:
    # - Ch 1..49: completely unchanged
    # - Ch 10: minor prose polish (same title -> Tier 2 modified)
    # - Ch 20: title renamed, body preserved (Tier 3 modified)
    # - Ch 30: deleted
    # - Ch 40: split into two half-chapters (1:2 contention -> ambiguous!)
    # - After Ch 50: insert 2 brand-new chapters, shifting all remaining ~150 chapter numbers!
    v2_raw_blocks: list[tuple[str, str]] = []
    for i in range(1, 201):
        if i == 30:
            continue  # Deleted
        body = _chapter_body(i)
        title_suffix = f"秘境探幽_{i}"

        if i == 10:
            body = body.replace("剑法切磋与阵法推演细节", "剑法切磋、丹道印证与阵法推演细节")
        elif i == 20:
            title_suffix = "全新章节名_星河倒悬"
        elif i == 40:
            half_point = len(body) // 2
            v2_raw_blocks.append((f"秘境探幽_{i}_上", body[:half_point]))
            v2_raw_blocks.append((f"秘境探幽_{i}_下", body[half_point:]))
            continue

        v2_raw_blocks.append((title_suffix, body))

        if i == 50:
            v2_raw_blocks.append(
                (
                    "新插剧情甲_意外来客",
                    "全新插入的独立支线剧情第一章，完全不同的南疆蛊术故事。" * 3,
                )
            )
            v2_raw_blocks.append(
                (
                    "新插剧情乙_迷雾重重",
                    "全新插入的独立支线剧情第二章，完全不同的西域沙海奇遇。" * 3,
                )
            )

    # Renumber sequentially 1..N just as a novelist's export tool does
    v2_lines = [
        f"第{new_no}章 {t_suf}\n{b_txt}\n"
        for new_no, (t_suf, b_txt) in enumerate(v2_raw_blocks, start=1)
    ]
    v2_src = tmp_path / "novel_200_v2.txt"
    v2_src.write_text("\n".join(v2_lines), encoding="utf-8")
    v1_mat.write_text("# 修订版大纲\n补充插章说明。\n", encoding="utf-8")
    added_mat = tmp_path / "characters.md"
    added_mat.write_text("# 新增人物表\n", encoding="utf-8")

    v2_proj = tmp_path / "proj_v2"
    v2_res = import_project(
        ImportConfig(
            source_path=v2_src,
            output_dir=v2_proj,
            material_paths=[v1_mat, added_mat],
            outline_status="partial",
        )
    )
    new_snaps = load_snapshots_from_project(v2_proj, v2_res.manifest)

    diff = compute_incremental_diff(
        base_manifest=v1_res.manifest,
        old_chapters=old_snaps,
        new_chapters=new_snaps,
        new_materials=v2_res.manifest.materials,
        new_source_sha256=(
            v2_res.manifest.source_metadata.source_sha256
            if v2_res.manifest.source_metadata
            else None
        ),
    )

    assert diff.prefilter_applied is False
    assert diff.has_ambiguous_chapters is True
    # Ch 1..29 minus {10, 20} (27) + Ch 41..50 (-1 del +1 split cancel out -> 10) = 37 unchanged
    assert diff.summary_counts["unchanged"] == 37
    # Ch 31..39 (9) + Ch 51..200 (150) have identical normalized text under shifted numbers = 159
    assert diff.summary_counts["moved_or_renumbered"] == 159
    assert diff.summary_counts["modified"] == 2
    assert diff.summary_counts["deleted"] == 1
    assert diff.summary_counts["added"] == 2
    assert diff.summary_counts["ambiguous"] == 2

    # Material diffs computed independently
    mat_status_by_name = {m.original_filename: m.diff_status for m in diff.material_diffs}
    assert mat_status_by_name["outline.md"] == "modified"
    assert mat_status_by_name["characters.md"] == "added"


def test_prefilter_guard_activates_when_unmatched_pool_exceeds_threshold(
    tmp_path: Path,
) -> None:
    """Verify Review Revision #4: >200 modified chapters activate O(N^2) anchor prefilter."""
    base_src = tmp_path / "tiny_init.txt"
    base_src.write_text("第1章 种子\n正文。\n", encoding="utf-8")
    base_res = import_project(ImportConfig(source_path=base_src, output_dir=tmp_path / "base_p"))

    old_pool: list[ChapterContentSnapshot] = []
    new_pool: list[ChapterContentSnapshot] = []
    for idx in range(1, 210):
        txt_old = f"第{idx}章 独立标题_{idx}\n" + _chapter_body(idx)
        txt_new = txt_old.replace("剑法切磋", "剑道论剑")
        old_pool.append(
            ChapterContentSnapshot(
                chapter_id=f"ch_{idx:04d}",
                seq_index=idx,
                raw_title=f"第{idx}章 独立标题_{idx}",
                clean_title=f"独立标题_{idx}",
                normalized_sha256=compute_normalized_sha256(txt_old),
                text=txt_old,
            )
        )
        new_pool.append(
            ChapterContentSnapshot(
                chapter_id=f"ch_{idx:04d}",
                seq_index=idx,
                raw_title=f"第{idx}章 独立标题_{idx}",
                clean_title=f"独立标题_{idx}",
                normalized_sha256=compute_normalized_sha256(txt_new),
                text=txt_new,
            )
        )

    diff = compute_incremental_diff(
        base_manifest=base_res.manifest,
        old_chapters=old_pool,
        new_chapters=new_pool,
        fuzzy_pool_prefilter_threshold=200,
    )
    assert diff.prefilter_applied is True
    assert diff.summary_counts["modified"] == 209
    assert diff.summary_counts["ambiguous"] == 0

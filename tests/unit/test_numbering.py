"""Unit tests for mixed numeral parsing, 4D ID decoupling, and Windows path safety."""

from __future__ import annotations

import pytest

from aj_novel_importer.core.numbering import (
    FRONT_MATTER_CHAPTER_ID,
    build_chapter_rel_path,
    int_to_chinese_numeral,
    mint_chapter_id,
    parse_chapter_number,
    sanitize_windows_path_component,
)


@pytest.mark.parametrize(
    ("raw_token", "expected"),
    [
        ("第一章", 1),
        ("第十章", 10),
        ("第十五章", 15),
        ("第一百零八章", 108),
        ("两千〇五章", 2005),
        ("第一零八章", 108),
        ("第二〇二六章", 2026),
        ("第廿三章", 23),
        ("第卅五回", 35),
        ("第１０８章", 108),
        ("Chapter 42", 42),
        ("Volume IV", 4),
        ("Book XII", 12),
        ("楔子", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_chapter_number_mixed_formats(raw_token: str | None, expected: int | None) -> None:
    assert parse_chapter_number(raw_token) == expected


def test_chinese_numeral_round_trip_landmarks() -> None:
    for n in (0, 1, 9, 10, 11, 19, 20, 105, 110, 1005, 10005, 10015, 20304, 99999):
        cn = int_to_chinese_numeral(n)
        assert parse_chapter_number(f"第{cn}章") == n


def test_multi_volume_chapter_reset_never_collides_across_layouts_and_extensions() -> None:
    """Volume 1 Chapter 1 and Volume 2 Chapter 1 must produce distinct collision-free paths."""
    p_fm = build_chapter_rel_path(
        seq_index=0,
        raw_chapter_no=None,
        clean_title="front_matter",
        chapter_ext="md",
    )
    assert p_fm == "正文/0000_front_matter.md"
    assert mint_chapter_id(0) == FRONT_MATTER_CHAPTER_ID

    for layout in ("flat", "volume_partitioned", "bucket_partitioned"):
        p1 = build_chapter_rel_path(
            seq_index=1,
            raw_chapter_no="第一章",
            clean_title="初入江湖",
            chapter_ext="md",
            volume_index=1,
            raw_volume_label="第一卷",
            storage_layout=layout,
            total_chapters=2,
        )
        p2 = build_chapter_rel_path(
            seq_index=2,
            raw_chapter_no="第一章",
            clean_title="初入江湖",
            chapter_ext="md",
            volume_index=2,
            raw_volume_label="第二卷",
            storage_layout=layout,
            total_chapters=2,
        )
        assert p1.lower() != p2.lower()
        assert p1.endswith(".md")

    p_txt = build_chapter_rel_path(
        seq_index=1,
        raw_chapter_no="第一章",
        clean_title="初入江湖",
        chapter_ext="txt",
        storage_layout="flat",
    )
    assert p_txt.endswith(".txt")


@pytest.mark.parametrize(
    "reserved_or_dirty",
    [
        "CON",
        "aux",
        "NUL.txt",
        "COM1",
        "LPT9",
        '第一章: 谁是"真凶"? <终局>|*...',
        "   ...   ",
        "超长标题" * 30,
    ],
)
def test_windows_filename_sanitization_pipeline(reserved_or_dirty: str) -> None:
    cleaned = sanitize_windows_path_component(reserved_or_dirty, max_length=60)
    assert 1 <= len(cleaned) <= 60
    assert not cleaned.endswith((".", " "))
    for ch in '<>:"/\\|?*':
        assert ch not in cleaned
    stem_upper = cleaned.split(".", 1)[0].upper()
    assert stem_upper not in {"CON", "PRN", "AUX", "NUL", "COM1", "LPT9"}

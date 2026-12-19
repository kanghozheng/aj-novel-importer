"""Unit tests for multi-encoding confidence scoring and strict BOM/ambiguity gates."""

from __future__ import annotations

from pathlib import Path

import pytest

from aj_novel_importer.core.encoding import detect_file_encoding
from aj_novel_importer.exceptions import (
    EXIT_ENCODING_BLOCKED,
    EXIT_USAGE_OR_CONFIG_ERROR,
    EncodingBlockedError,
    UsageOrConfigError,
)

SAMPLE_NOVEL_PARAGRAPH = (
    "第一章 风起青萍\n"
    "深秋的夜雨敲打着青石阶，少年推开斑驳的木门，望向远处连绵起伏的苍翠群山。\n"
    "“师父说过，世间剑道万千，唯有守住本心方能破开迷雾！”他低声呢喃道。\n"
)


def test_detect_utf8_without_gb18030_mojibake_misclassification(tmp_path: Path) -> None:
    """UTF-8 Chinese text must beat GB18030 by a wide confidence margin."""
    fpath = tmp_path / "utf8_novel.txt"
    fpath.write_bytes((SAMPLE_NOVEL_PARAGRAPH * 20).encode("utf-8"))

    res = detect_file_encoding(fpath)
    assert res.selected_encoding == "utf-8"
    assert res.detected_bom is None
    assert res.encoding_source == "auto_high_confidence"
    assert res.confidence >= 0.85


def test_detect_gbk_and_reject_utf8_misclassification(tmp_path: Path) -> None:
    """GBK/GB18030 encoded novel must fail UTF-8 strict decode and resolve to gb18030."""
    fpath = tmp_path / "gbk_novel.txt"
    fpath.write_bytes((SAMPLE_NOVEL_PARAGRAPH * 20).encode("gbk"))

    res = detect_file_encoding(fpath)
    assert res.selected_encoding == "gb18030"
    assert res.confidence >= 0.85
    by_name = {c.encoding: c for c in res.candidates}
    assert by_name["utf-8"].strict_decode_passed is False
    assert by_name["utf-8"].confidence == 0.0


def test_multi_window_sampling_catches_ascii_header_plus_gbk_tail(tmp_path: Path) -> None:
    """A 220 KB file with 90 KB pure ASCII header and GBK Chinese tail must detect gb18030."""
    fpath = tmp_path / "ascii_head_gbk_tail.txt"
    ascii_header = ("Project Prelude Metadata Line 1234567890\r\n" * 2_500).encode("ascii")
    gbk_tail = (SAMPLE_NOVEL_PARAGRAPH * 800).encode("gbk")
    fpath.write_bytes(ascii_header + gbk_tail)
    assert fpath.stat().st_size > 65_536 * 3

    res = detect_file_encoding(fpath)
    assert res.selected_encoding == "gb18030"


def test_bom_detection_utf8_sig_utf16_and_utf32_rejection(tmp_path: Path) -> None:
    utf8_bom = tmp_path / "bom_utf8.txt"
    utf8_bom.write_bytes(b"\xef\xbb\xbf" + SAMPLE_NOVEL_PARAGRAPH.encode("utf-8"))
    res_u8 = detect_file_encoding(utf8_bom)
    assert res_u8.selected_encoding == "utf-8-sig"
    assert res_u8.detected_bom == "UTF-8-BOM"
    assert res_u8.encoding_source == "bom"

    u16_le = tmp_path / "bom_u16le.txt"
    u16_le.write_bytes(b"\xff\xfe" + SAMPLE_NOVEL_PARAGRAPH.encode("utf-16-le"))
    res_16 = detect_file_encoding(u16_le)
    assert res_16.selected_encoding == "utf-16-le"
    assert res_16.detected_bom == "UTF-16LE-BOM"

    u32 = tmp_path / "bom_u32.txt"
    u32.write_bytes(b"\xff\xfe\x00\x00" + b"test")
    with pytest.raises(EncodingBlockedError) as exc_info:
        detect_file_encoding(u32)
    assert exc_info.value.exit_code == EXIT_ENCODING_BLOCKED


def test_low_confidence_rare_chars_or_corrupt_bytes_blocks_with_exit_3(tmp_path: Path) -> None:
    # Construct rare CJK Extension-B characters outside GB2312 Level-1 common set
    rare_text = "𠀀𠀁𠀂𠀃𠀄𠀅𠀆𠀇𠀈𠀉" * 40
    rare_path = tmp_path / "rare_ext_b.txt"
    rare_path.write_bytes(rare_text.encode("utf-8"))

    with pytest.raises(EncodingBlockedError) as exc_info:
        detect_file_encoding(rare_path)
    assert exc_info.value.exit_code == EXIT_ENCODING_BLOCKED

    # Explicit --encoding bypasses auto-detection ambiguity
    explicit_res = detect_file_encoding(rare_path, explicit_encoding="utf-8")
    assert explicit_res.selected_encoding == "utf-8"
    assert explicit_res.encoding_source == "user_specified"


def test_empty_file_and_unknown_explicit_encoding(tmp_path: Path) -> None:
    empty = tmp_path / "empty.txt"
    empty.write_bytes(b"")
    res = detect_file_encoding(empty)
    assert res.selected_encoding == "utf-8"

    with pytest.raises(UsageOrConfigError) as exc_info:
        detect_file_encoding(empty, explicit_encoding="non-existent-codec-xyz")
    assert exc_info.value.exit_code == EXIT_USAGE_OR_CONFIG_ERROR

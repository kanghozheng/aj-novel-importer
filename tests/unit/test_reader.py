"""Unit tests for BinaryLineStreamReader exact byte offsets and strict decode errors."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from aj_novel_importer.core.reader import (
    BinaryLineStreamReader,
    decode_raw_slice_strict,
    read_exact_byte_slice,
)
from aj_novel_importer.exceptions import EXIT_ENCODING_BLOCKED, EncodingBlockedError


def test_streaming_reader_cross_chunk_crlf_and_multibyte_boundaries(tmp_path: Path) -> None:
    """Tiny 17-byte chunks must preserve exact byte offsets across CRLF/LF/CR boundaries."""
    raw = (
        "第一行：春江潮水连海平\r\n"
        "第二行：海上明月共潮生\n"
        "第三行：滟滟随波千万里\r"
        "第四行：何处春江无月明"
    ).encode()
    fpath = tmp_path / "mixed_endings.txt"
    fpath.write_bytes(raw)

    reader = BinaryLineStreamReader(fpath, encoding="utf-8", chunk_size=17)
    lines = list(reader)

    assert len(lines) == 4
    assert [ln.ending for ln in lines] == ["crlf", "lf", "cr", "none"]
    assert [ln.line_no for ln in lines] == [1, 2, 3, 4]
    assert lines[0].byte_start == 0
    assert lines[-1].byte_end == len(raw)

    for prev, curr in itertools.pairwise(lines):
        assert prev.byte_end == curr.byte_start

    reconstructed = b"".join(ln.raw_bytes for ln in lines)
    assert reconstructed == raw

    # Verify O(1) disk byte-slice seek matches every line
    for idx, ln in enumerate(lines):
        disk_slice = read_exact_byte_slice(fpath, ln.byte_start, ln.byte_end)
        assert disk_slice == ln.raw_bytes
        decoded = decode_raw_slice_strict(disk_slice, encoding="utf-8", is_file_start=(idx == 0))
        assert decoded.rstrip("\r\n") == ln.text


def test_strict_stream_reader_pinpoints_exact_corrupt_byte_offset(tmp_path: Path) -> None:
    """A corrupt byte late in the stream must raise EncodingBlockedError with exact offset."""
    prefix = ("正常中文段落内容\n" * 50).encode("utf-8")
    bad_byte_pos = len(prefix) + len("前半句正常".encode())
    corrupt_payload = prefix + "前半句正常".encode() + b"\xff\xfe" + "后半句\n".encode()

    fpath = tmp_path / "corrupt_tail.txt"
    fpath.write_bytes(corrupt_payload)

    reader = BinaryLineStreamReader(fpath, encoding="utf-8", chunk_size=64)
    with pytest.raises(EncodingBlockedError) as exc_info:
        list(reader)

    err = exc_info.value
    assert err.exit_code == EXIT_ENCODING_BLOCKED
    assert err.byte_offset == bad_byte_pos
    assert err.line_no == 51


def test_utf8_sig_and_utf16le_bom_streaming(tmp_path: Path) -> None:
    text_lines = ["楔子 寒夜", "风雪夜归人。"]
    u8_bom_file = tmp_path / "u8sig.txt"
    u8_bom_file.write_bytes(b"\xef\xbb\xbf" + "\r\n".join(text_lines).encode("utf-8"))

    u8_streamed = list(BinaryLineStreamReader(u8_bom_file, encoding="utf-8-sig", chunk_size=16))
    assert [ln.text for ln in u8_streamed] == text_lines
    assert u8_streamed[0].byte_start == 0
    assert u8_streamed[-1].byte_end == u8_bom_file.stat().st_size

    u16_file = tmp_path / "u16le.txt"
    u16_file.write_bytes(b"\xff\xfe" + "\r\n".join(text_lines).encode("utf-16-le"))
    u16_streamed = list(BinaryLineStreamReader(u16_file, encoding="utf-16-le", chunk_size=18))
    assert [ln.text for ln in u16_streamed] == text_lines
    assert u16_streamed[0].byte_start == 0
    assert u16_streamed[-1].byte_end == u16_file.stat().st_size

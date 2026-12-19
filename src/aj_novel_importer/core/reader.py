"""Binary chunked streaming line reader with exact byte-offset tracking (stdlib-only)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from aj_novel_importer.core.encoding import canonicalize_encoding_name
from aj_novel_importer.exceptions import EncodingBlockedError, UsageOrConfigError

DEFAULT_CHUNK_SIZE: Final[int] = 65_536  # 64 KiB
LineEndingKind = Literal["crlf", "lf", "cr", "none"]


@dataclass(frozen=True, slots=True)
class StreamLine:
    """A single decoded line accompanied by its exact physical byte slice in source."""

    line_no: int
    byte_start: int
    byte_end: int
    raw_bytes: bytes
    text: str
    ending: LineEndingKind


def _split_ascii_newline_bytes(raw_line: bytes) -> tuple[bytes, LineEndingKind]:
    if raw_line.endswith(b"\r\n"):
        return (raw_line[:-2], "crlf")
    if raw_line.endswith(b"\n"):
        return (raw_line[:-1], "lf")
    if raw_line.endswith(b"\r"):
        return (raw_line[:-1], "cr")
    return (raw_line, "none")


def _decode_strict_line(
    content_bytes: bytes,
    *,
    codec_name: str,
    line_no: int,
    content_byte_start: int,
) -> str:
    try:
        return content_bytes.decode(codec_name, errors="strict")
    except UnicodeDecodeError as exc:
        bad_offset = content_byte_start + exc.start
        hex_window_start = max(0, exc.start - 8)
        hex_window_end = min(len(content_bytes), exc.end + 8)
        hex_preview = content_bytes[hex_window_start:hex_window_end].hex(" ")
        raise EncodingBlockedError(
            f"Strict '{codec_name}' decoding failed at line {line_no}, "
            f"byte offset {bad_offset} ({exc.reason}). Context hex: [{hex_preview}]",
            error_code="STRICT_DECODE_BYTE_ERROR",
            byte_offset=bad_offset,
            line_no=line_no,
            details={
                "encoding": codec_name,
                "reason": exc.reason,
                "bad_byte_end": content_byte_start + exc.end,
                "context_hex": hex_preview,
            },
        ) from exc


def _iter_ascii_delimited_lines(
    path: Path,
    *,
    codec_name: str,
    chunk_size: int,
) -> Iterator[StreamLine]:
    """Stream lines for ASCII-newline-safe encodings (UTF-8, UTF-8-SIG, GB18030, GBK)."""
    strip_utf8_bom_first_line = codec_name == "utf-8-sig"
    row_codec = "utf-8" if codec_name == "utf-8-sig" else codec_name

    line_no = 0
    line_byte_start = 0
    pending = bytearray()

    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            is_eof = len(chunk) == 0
            if chunk:
                pending.extend(chunk)

            scan_limit = len(pending)
            # Hold trailing '\r' until next chunk arrives in case it is split '\r\n'
            if not is_eof and scan_limit > 0 and pending[scan_limit - 1] == 0x0D:
                scan_limit -= 1

            cursor = 0
            while cursor < scan_limit:
                lf_pos = pending.find(b"\n", cursor, scan_limit)
                cr_pos = pending.find(b"\r", cursor, scan_limit)

                if lf_pos == -1 and cr_pos == -1:
                    break

                if cr_pos != -1 and (lf_pos == -1 or cr_pos < lf_pos):
                    if cr_pos + 1 < len(pending) and pending[cr_pos + 1] == 0x0A:
                        raw_line = bytes(pending[cursor : cr_pos + 2])
                        cursor = cr_pos + 2
                    else:
                        raw_line = bytes(pending[cursor : cr_pos + 1])
                        cursor = cr_pos + 1
                else:
                    raw_line = bytes(pending[cursor : lf_pos + 1])
                    cursor = lf_pos + 1

                line_no += 1
                line_byte_end = line_byte_start + len(raw_line)
                content_bytes, ending = _split_ascii_newline_bytes(raw_line)
                bom_offset = 0
                if (
                    line_no == 1
                    and strip_utf8_bom_first_line
                    and content_bytes.startswith(b"\xef\xbb\xbf")
                ):
                    content_bytes = content_bytes[3:]
                    bom_offset = 3

                text = _decode_strict_line(
                    content_bytes,
                    codec_name=row_codec,
                    line_no=line_no,
                    content_byte_start=line_byte_start + bom_offset,
                )
                yield StreamLine(
                    line_no=line_no,
                    byte_start=line_byte_start,
                    byte_end=line_byte_end,
                    raw_bytes=raw_line,
                    text=text,
                    ending=ending,
                )
                line_byte_start = line_byte_end

            if cursor > 0:
                del pending[:cursor]

            if is_eof:
                if len(pending) > 0:
                    raw_line = bytes(pending)
                    pending.clear()
                    line_no += 1
                    line_byte_end = line_byte_start + len(raw_line)
                    content_bytes, ending = _split_ascii_newline_bytes(raw_line)
                    bom_offset = 0
                    if (
                        line_no == 1
                        and strip_utf8_bom_first_line
                        and content_bytes.startswith(b"\xef\xbb\xbf")
                    ):
                        content_bytes = content_bytes[3:]
                        bom_offset = 3

                    text = _decode_strict_line(
                        content_bytes,
                        codec_name=row_codec,
                        line_no=line_no,
                        content_byte_start=line_byte_start + bom_offset,
                    )
                    yield StreamLine(
                        line_no=line_no,
                        byte_start=line_byte_start,
                        byte_end=line_byte_end,
                        raw_bytes=raw_line,
                        text=text,
                        ending=ending,
                    )
                    line_byte_start = line_byte_end
                break


def _iter_utf16_lines(
    path: Path,
    *,
    codec_name: str,
    chunk_size: int,
) -> Iterator[StreamLine]:
    """Stream lines on 2-byte code-unit boundaries for UTF-16LE / UTF-16BE files."""
    with path.open("rb") as fh:
        head = fh.read(2)

    resolved_codec = codec_name
    has_bom = False
    if head == b"\xff\xfe":
        resolved_codec = "utf-16-le"
        has_bom = True
    elif head == b"\xfe\xff":
        resolved_codec = "utf-16-be"
        has_bom = True
    elif resolved_codec == "utf-16":
        raise EncodingBlockedError(
            "UTF-16 without BOM requires explicit 'utf-16-le' or 'utf-16-be'.",
            error_code="UTF16_MISSING_BOM",
            byte_offset=0,
        )

    cr_unit = b"\x0d\x00" if resolved_codec == "utf-16-le" else b"\x00\x0d"
    lf_unit = b"\x0a\x00" if resolved_codec == "utf-16-le" else b"\x00\x0a"
    even_chunk = max(4, chunk_size - (chunk_size % 2))

    line_no = 0
    line_byte_start = 0
    pending = bytearray()

    with path.open("rb") as fh:
        while True:
            chunk = fh.read(even_chunk)
            is_eof = len(chunk) == 0
            if chunk:
                pending.extend(chunk)

            if is_eof and (len(pending) % 2 != 0):
                bad_pos = line_byte_start + len(pending) - 1
                raise EncodingBlockedError(
                    f"Odd byte length in {resolved_codec} stream at byte offset {bad_pos}.",
                    error_code="STRICT_DECODE_BYTE_ERROR",
                    byte_offset=bad_pos,
                    line_no=line_no + 1,
                )

            usable_len = len(pending) - (len(pending) % 2)
            if not is_eof and usable_len >= 2 and pending[usable_len - 2 : usable_len] == cr_unit:
                usable_len -= 2

            cursor = 0
            idx = 0
            while idx < usable_len:
                unit = bytes(pending[idx : idx + 2])
                if unit == lf_unit:
                    raw_line = bytes(pending[cursor : idx + 2])
                    ending: LineEndingKind = "lf"
                    content_end = idx
                    cursor = idx + 2
                    idx = cursor
                elif unit == cr_unit:
                    if idx + 4 <= len(pending) and bytes(pending[idx + 2 : idx + 4]) == lf_unit:
                        raw_line = bytes(pending[cursor : idx + 4])
                        ending = "crlf"
                        content_end = idx
                        cursor = idx + 4
                    else:
                        raw_line = bytes(pending[cursor : idx + 2])
                        ending = "cr"
                        content_end = idx
                        cursor = idx + 2
                    idx = cursor
                else:
                    idx += 2
                    continue

                content_bytes = bytes(pending[cursor - len(raw_line) : content_end])
                line_no += 1
                line_byte_end = line_byte_start + len(raw_line)
                bom_offset = 0
                if line_no == 1 and has_bom and len(content_bytes) >= 2:
                    content_bytes = content_bytes[2:]
                    bom_offset = 2

                text = _decode_strict_line(
                    content_bytes,
                    codec_name=resolved_codec,
                    line_no=line_no,
                    content_byte_start=line_byte_start + bom_offset,
                )
                yield StreamLine(
                    line_no=line_no,
                    byte_start=line_byte_start,
                    byte_end=line_byte_end,
                    raw_bytes=raw_line,
                    text=text,
                    ending=ending,
                )
                line_byte_start = line_byte_end

            if cursor > 0:
                del pending[:cursor]

            if is_eof:
                if len(pending) > 0:
                    raw_line = bytes(pending)
                    pending.clear()
                    line_no += 1
                    line_byte_end = line_byte_start + len(raw_line)
                    content_bytes = raw_line
                    bom_offset = 0
                    if line_no == 1 and has_bom and len(content_bytes) >= 2:
                        content_bytes = content_bytes[2:]
                        bom_offset = 2
                    text = _decode_strict_line(
                        content_bytes,
                        codec_name=resolved_codec,
                        line_no=line_no,
                        content_byte_start=line_byte_start + bom_offset,
                    )
                    yield StreamLine(
                        line_no=line_no,
                        byte_start=line_byte_start,
                        byte_end=line_byte_end,
                        raw_bytes=raw_line,
                        text=text,
                        ending="none",
                    )
                    line_byte_start = line_byte_end
                break


class BinaryLineStreamReader:
    """Memory-bounded binary line stream reader yielding ``StreamLine`` objects."""

    def __init__(
        self,
        path: Path,
        *,
        encoding: str,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
    ) -> None:
        if not path.exists() or not path.is_file():
            raise UsageOrConfigError(f"Source file does not exist: {path}")
        if chunk_size < 16:
            raise UsageOrConfigError("chunk_size must be >= 16 bytes.")
        self.path = path
        self.encoding = canonicalize_encoding_name(encoding)
        self.chunk_size = chunk_size

    def __iter__(self) -> Iterator[StreamLine]:
        if self.encoding.startswith("utf-16"):
            yield from _iter_utf16_lines(
                self.path, codec_name=self.encoding, chunk_size=self.chunk_size
            )
        else:
            yield from _iter_ascii_delimited_lines(
                self.path, codec_name=self.encoding, chunk_size=self.chunk_size
            )


def read_exact_byte_slice(path: Path, byte_start: int, byte_end: int) -> bytes:
    """Seek and read an exact ``[byte_start, byte_end)`` physical byte slice from disk."""
    if byte_start < 0 or byte_end < byte_start:
        raise UsageOrConfigError(f"Invalid byte slice [{byte_start}, {byte_end}).")
    length = byte_end - byte_start
    if length == 0:
        return b""
    with path.open("rb") as fh:
        fh.seek(byte_start)
        data = fh.read(length)
    if len(data) != length:
        raise UsageOrConfigError(
            f"Short read on '{path.name}': expected {length} bytes "
            f"at {byte_start}, got {len(data)}."
        )
    return data


def decode_raw_slice_strict(
    raw_slice: bytes,
    *,
    encoding: str,
    is_file_start: bool = False,
) -> str:
    """Decode a physical chapter byte slice strictly, stripping leading BOM at file offset 0."""
    codec_name = canonicalize_encoding_name(encoding)
    payload = raw_slice
    if is_file_start:
        if codec_name in ("utf-8-sig", "utf-8") and payload.startswith(b"\xef\xbb\xbf"):
            payload = payload[3:]
        elif codec_name.startswith("utf-16") and (
            payload.startswith(b"\xff\xfe") or payload.startswith(b"\xfe\xff")
        ):
            payload = payload[2:]

    row_codec = "utf-8" if codec_name == "utf-8-sig" else codec_name
    if row_codec == "utf-16":
        row_codec = "utf-16-be" if raw_slice.startswith(b"\xfe\xff") else "utf-16-le"
    return payload.decode(row_codec, errors="strict")


__all__ = [
    "DEFAULT_CHUNK_SIZE",
    "BinaryLineStreamReader",
    "LineEndingKind",
    "StreamLine",
    "decode_raw_slice_strict",
    "read_exact_byte_slice",
]

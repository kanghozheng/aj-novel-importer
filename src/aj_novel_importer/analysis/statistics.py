"""Byte, character, CJK ideograph, and line-ending statistics (stdlib-only)."""

from __future__ import annotations

from dataclasses import dataclass

from aj_novel_importer.core.normalizer import strip_leading_bom
from aj_novel_importer.core.reader import LineEndingKind


def is_cjk_ideograph(ch: str) -> bool:
    """Return True if ``ch`` is a CJK Unified/Compatibility Ideograph or '〇' (U+3007)."""
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF  # CJK Unified Ideographs
        or 0x3400 <= code <= 0x4DBF  # Extension A
        or 0xF900 <= code <= 0xFAFF  # Compatibility Ideographs
        or 0x20000 <= code <= 0x323AF  # Extensions B through I
        or code == 0x3007  # Ideographic Number Zero '〇'
    )


@dataclass(frozen=True, slots=True)
class TextCharStats:
    """Character count breakdown distinguishing raw, non-whitespace, and CJK counts."""

    raw_char_count: int
    non_ws_char_count: int
    cjk_char_count: int


@dataclass(frozen=True, slots=True)
class LineEndingStats:
    """Line terminator distribution across a streamed source file."""

    crlf: int = 0
    lf: int = 0
    cr: int = 0

    def to_dict(self) -> dict[str, int]:
        return {"crlf": self.crlf, "lf": self.lf, "cr": self.cr}


class LineEndingAccumulator:
    """Mutable streaming accumulator for line-ending counts."""

    __slots__ = ("_cr", "_crlf", "_lf")

    def __init__(self) -> None:
        self._crlf = 0
        self._lf = 0
        self._cr = 0

    def observe(self, ending: LineEndingKind) -> None:
        if ending == "crlf":
            self._crlf += 1
        elif ending == "lf":
            self._lf += 1
        elif ending == "cr":
            self._cr += 1

    def snapshot(self) -> LineEndingStats:
        return LineEndingStats(crlf=self._crlf, lf=self._lf, cr=self._cr)


def compute_text_statistics(text: str) -> TextCharStats:
    """Compute raw, non-whitespace, and CJK character counts on decoded text."""
    cleaned = strip_leading_bom(text)
    raw_count = len(cleaned)
    non_ws = 0
    cjk = 0
    for ch in cleaned:
        if not ch.isspace() and ch != "\ufeff":
            non_ws += 1
            if is_cjk_ideograph(ch):
                cjk += 1
    return TextCharStats(
        raw_char_count=raw_count,
        non_ws_char_count=non_ws,
        cjk_char_count=cjk,
    )


__all__ = [
    "LineEndingAccumulator",
    "LineEndingStats",
    "TextCharStats",
    "compute_text_statistics",
    "is_cjk_ideograph",
]

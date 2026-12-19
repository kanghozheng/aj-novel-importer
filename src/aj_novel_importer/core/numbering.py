"""Numeral parsing, 4D chapter ID decoupling, and Windows-safe path builder (stdlib-only)."""

from __future__ import annotations

import re
from typing import Final, Literal

from aj_novel_importer.exceptions import UsageOrConfigError

FRONT_MATTER_CHAPTER_ID: Final[str] = "ch_0000_front_matter"

ChapterExt = Literal["md", "txt"]
StorageLayoutKind = Literal["flat", "volume_partitioned", "bucket_partitioned"]

_ILLEGAL_WIN_CHARS_RE: Final[re.Pattern[str]] = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]+')
_WHITESPACE_RUN_RE: Final[re.Pattern[str]] = re.compile(r"\s+")
_UNDERSCORE_RUN_RE: Final[re.Pattern[str]] = re.compile(r"_+")
_TOKEN_AFFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:第|chapter|volume|vol\.?|book|part)\s*|\s*(?:章|节|回|卷|部|集|篇|季|话|幕|折)$",
    re.IGNORECASE,
)
_ROMAN_VALID_RE: Final[re.Pattern[str]] = re.compile(
    r"^M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$",
    re.IGNORECASE,
)

_WINDOWS_RESERVED_NAMES: Final[frozenset[str]] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(10)),
        *(f"LPT{i}" for i in range(10)),
    }
)

_CN_DIGITS: Final[dict[str, int]] = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "壹": 1,
    "二": 2,
    "贰": 2,
    "两": 2,
    "三": 3,
    "叁": 3,
    "四": 4,
    "肆": 4,
    "五": 5,
    "伍": 5,
    "六": 6,
    "陆": 6,
    "七": 7,
    "柒": 7,
    "八": 8,
    "捌": 8,
    "九": 9,
    "玖": 9,
}
_CN_SPECIAL_TENS: Final[dict[str, int]] = {"廿": 20, "卅": 30, "卌": 40}
_CN_SMALL_UNITS: Final[dict[str, int]] = {
    "十": 10,
    "拾": 10,
    "百": 100,
    "佰": 100,
    "千": 1_000,
    "仟": 1_000,
}
_CN_BIG_UNITS: Final[dict[str, int]] = {
    "万": 10_000,
    "萬": 10_000,
    "亿": 100_000_000,
    "億": 100_000_000,
}
_ROMAN_VALUES: Final[dict[str, int]] = {
    "I": 1,
    "V": 5,
    "X": 10,
    "L": 50,
    "C": 100,
    "D": 500,
    "M": 1000,
}
_INT_TO_CN_CHAR: Final[tuple[str, ...]] = (
    "零",
    "一",
    "二",
    "三",
    "四",
    "五",
    "六",
    "七",
    "八",
    "九",
)


def _parse_roman_numeral(token: str) -> int | None:
    upper = token.upper()
    if not upper or not _ROMAN_VALID_RE.match(upper):
        return None
    total = 0
    prev = 0
    for ch in reversed(upper):
        val = _ROMAN_VALUES[ch]
        if val < prev:
            total -= val
        else:
            total += val
            prev = val
    return total if total > 0 else None


def _parse_chinese_numeral(token: str) -> int | None:
    if not token:
        return None

    # Positional direct-digit notation such as "一零八" (108) or "二〇二六" (2026)
    if all(ch in _CN_DIGITS for ch in token):
        value = 0
        for ch in token:
            value = value * 10 + _CN_DIGITS[ch]
        return value

    total = 0
    section = 0
    current = 0
    has_pending_digit = False
    seen_any = False

    for ch in token:
        if ch in _CN_DIGITS:
            digit = _CN_DIGITS[ch]
            current = digit
            has_pending_digit = digit > 0
            seen_any = True
        elif ch in _CN_SPECIAL_TENS:
            if has_pending_digit:
                return None
            section += _CN_SPECIAL_TENS[ch]
            current = 0
            has_pending_digit = False
            seen_any = True
        elif ch in _CN_SMALL_UNITS:
            unit = _CN_SMALL_UNITS[ch]
            if not has_pending_digit:
                if unit == 10:
                    current = 1
                else:
                    return None
            section += current * unit
            current = 0
            has_pending_digit = False
            seen_any = True
        elif ch in _CN_BIG_UNITS:
            unit = _CN_BIG_UNITS[ch]
            section += current
            if section == 0 and total == 0:
                return None
            total += section * unit
            section = 0
            current = 0
            has_pending_digit = False
            seen_any = True
        else:
            return None

    return (total + section + current) if seen_any else None


def _section_to_chinese(section: int) -> str:
    """Convert an integer in 1..9999 into standard Chinese numerals."""
    units = ("", "十", "百", "千")
    parts: list[str] = []
    zero_pending = False
    for unit_idx in range(3, -1, -1):
        divisor = 10**unit_idx
        digit = (section // divisor) % 10
        if digit == 0:
            if parts:
                zero_pending = True
        else:
            if zero_pending:
                parts.append("零")
                zero_pending = False
            parts.append(_INT_TO_CN_CHAR[digit] + units[unit_idx])
    result = "".join(parts)
    if result.startswith("一十"):
        return result[1:]
    return result


def int_to_chinese_numeral(value: int) -> str:
    """Convert a non-negative integer (0..99,999,999) into canonical Chinese numerals."""
    if value < 0 or value > 99_999_999:
        raise UsageOrConfigError(f"int_to_chinese_numeral out of supported range: {value}")
    if value == 0:
        return "零"
    high = value // 10_000
    low = value % 10_000
    if high == 0:
        return _section_to_chinese(low)
    high_str = _section_to_chinese(high) + "万"
    if low == 0:
        return high_str
    low_str = _section_to_chinese(low)
    # Leading "一十" after "万零" should keep explicit "一" (e.g., 10015 -> "一万零一十五")
    if 10 <= low < 20:
        low_str = "一" + low_str
    if low < 1_000:
        return high_str + "零" + low_str
    return high_str + low_str


def parse_chapter_number(raw_token: str | None) -> int | None:
    """Parse Arabic, fullwidth Arabic, Chinese, or Roman chapter/volume numbers."""
    if raw_token is None:
        return None
    stripped = raw_token.strip()
    if not stripped:
        return None

    core = _TOKEN_AFFIX_RE.sub("", stripped).strip()
    if not core:
        return None

    if core.isdecimal():
        return int(core)

    cn_val = _parse_chinese_numeral(core)
    if cn_val is not None:
        return cn_val

    return _parse_roman_numeral(core)


def mint_chapter_id(ordinal: int, *, width: int = 4) -> str:
    """Mint a stable logical ``chapter_id`` decoupled from future ``seq_index`` shifts.

    Review Revision #2:
    - ``ordinal == 0`` always yields ``"ch_0000_front_matter"``.
    - ``ordinal >= 1`` yields ``f"ch_{ordinal:0{pad}d}"``.
    Once minted, a ``chapter_id`` remains bound to the chapter across renumberings.
    """
    if ordinal < 0:
        raise UsageOrConfigError(f"ordinal must be >= 0, got {ordinal}")
    if ordinal == 0:
        return FRONT_MATTER_CHAPTER_ID
    pad = max(4, width)
    return f"ch_{ordinal:0{pad}d}"


def sanitize_windows_path_component(
    raw_name: str,
    *,
    max_length: int = 80,
    fallback: str = "untitled",
) -> str:
    """Sanitize a filename/directory component through the 5-step Windows safety pipeline."""
    if max_length < 8:
        raise UsageOrConfigError("max_length must be >= 8.")

    step1 = _ILLEGAL_WIN_CHARS_RE.sub("_", raw_name)
    step1 = _WHITESPACE_RUN_RE.sub("_", step1)
    step1 = _UNDERSCORE_RUN_RE.sub("_", step1)

    step2 = step1.strip(" ._")
    if not step2:
        step2 = fallback

    step3 = step2[:max_length].rstrip(" ._")
    if not step3:
        step3 = fallback[:max_length]

    stem_upper = step3.split(".", 1)[0].upper()
    if stem_upper in _WINDOWS_RESERVED_NAMES:
        prefixed = f"safe_{step3}"
        step3 = prefixed[:max_length].rstrip(" ._")

    return step3


def build_chapter_rel_path(
    *,
    seq_index: int,
    raw_chapter_no: str | None,
    clean_title: str,
    chapter_ext: ChapterExt = "md",
    volume_index: int | None = None,
    raw_volume_label: str | None = None,
    storage_layout: StorageLayoutKind = "flat",
    total_chapters: int = 1,
    bucket_size: int = 500,
    content_root: str = "正文",
) -> str:
    """Construct a collision-free POSIX relative path under ``正文/``."""
    if seq_index < 0:
        raise UsageOrConfigError(f"seq_index must be >= 0, got {seq_index}")
    if chapter_ext not in ("md", "txt"):
        raise UsageOrConfigError(f"Unsupported chapter_ext: {chapter_ext!r}")
    if bucket_size <= 0:
        raise UsageOrConfigError("bucket_size must be > 0.")

    pad = max(4, len(str(max(1, total_chapters))))
    root = sanitize_windows_path_component(content_root, fallback="content")

    if seq_index == 0:
        return f"{root}/{'0' * pad}_front_matter.{chapter_ext}"

    label_parts: list[str] = []
    if raw_chapter_no and raw_chapter_no.strip():
        label_parts.append(raw_chapter_no.strip())
    if (
        clean_title
        and clean_title.strip()
        and clean_title.strip() != (raw_chapter_no or "").strip()
    ):
        label_parts.append(clean_title.strip())
    combined_label = "_".join(label_parts) if label_parts else "chapter"
    safe_stem = sanitize_windows_path_component(combined_label, max_length=64, fallback="chapter")

    if storage_layout == "volume_partitioned":
        if volume_index is not None:
            vol_tag = (
                sanitize_windows_path_component(raw_volume_label, max_length=40, fallback="vol")
                if raw_volume_label
                else "vol"
            )
            subdir = f"vol_{volume_index:03d}_{vol_tag}"
        else:
            subdir = "vol_000_default"
        filename = f"{seq_index:0{pad}d}_{safe_stem}.{chapter_ext}"
        return f"{root}/{subdir}/{filename}"

    if storage_layout == "bucket_partitioned":
        b_start = ((seq_index - 1) // bucket_size) * bucket_size + 1
        b_end = b_start + bucket_size - 1
        subdir = f"part_{b_start:0{pad}d}_{b_end:0{pad}d}"
        filename = f"{seq_index:0{pad}d}_{safe_stem}.{chapter_ext}"
        return f"{root}/{subdir}/{filename}"

    # Flat layout: embed volume tag when multi-volume numbering is present
    vol_prefix = f"v{volume_index:02d}_" if volume_index is not None else ""
    filename = f"{seq_index:0{pad}d}_{vol_prefix}{safe_stem}.{chapter_ext}"
    return f"{root}/{filename}"


__all__ = [
    "FRONT_MATTER_CHAPTER_ID",
    "ChapterExt",
    "StorageLayoutKind",
    "build_chapter_rel_path",
    "int_to_chinese_numeral",
    "mint_chapter_id",
    "parse_chapter_number",
    "sanitize_windows_path_component",
]

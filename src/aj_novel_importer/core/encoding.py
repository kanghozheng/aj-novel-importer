"""Multi-encoding confidence detection and strict decoding utilities (stdlib-only)."""

from __future__ import annotations

import codecs
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from aj_novel_importer.exceptions import EncodingBlockedError, UsageOrConfigError

SAMPLE_WINDOW_BYTES: Final[int] = 65_536  # 64 KiB per window
HIGH_CONFIDENCE_THRESHOLD: Final[float] = 0.85
MIN_CONFIDENCE_MARGIN: Final[float] = 0.15
CORRUPT_REPLACEMENT_WARN_RATIO: Final[float] = 0.001

EncodingSourceKind = Literal["bom", "auto_high_confidence", "user_specified"]


def _build_gb2312_level1_common_chars() -> frozenset[str]:
    """Generate the 3,755 GB2312 Level-1 high-frequency modern Chinese characters."""
    chars: list[str] = []
    for zone in range(0xB0, 0xD8):
        max_pos = 0xFA if zone == 0xD7 else 0xFF
        for pos in range(0xA1, max_pos):
            raw = bytes((zone, pos))
            try:
                chars.append(raw.decode("gb2312"))
            except UnicodeDecodeError:
                continue
    return frozenset(chars)


COMMON_CJK_CHARS: Final[frozenset[str]] = _build_gb2312_level1_common_chars()
COMMON_CJK_PUNCT: Final[frozenset[str]] = frozenset(
    "，。！？；：、“”‘’（）《》【】—…·～『』「」〈〉"
)
COMMON_PLAUSIBLE_SET: Final[frozenset[str]] = COMMON_CJK_CHARS | COMMON_CJK_PUNCT

_ENCODING_ALIASES: Final[dict[str, str]] = {
    "utf8": "utf-8",
    "utf-8": "utf-8",
    "utf-8-sig": "utf-8-sig",
    "utf8-sig": "utf-8-sig",
    "gb18030": "gb18030",
    "gbk": "gbk",
    "gb2312": "gb2312",
    "utf-16": "utf-16",
    "utf-16-le": "utf-16-le",
    "utf-16le": "utf-16-le",
    "utf-16-be": "utf-16-be",
    "utf-16be": "utf-16-be",
}


@dataclass(frozen=True, slots=True)
class CandidateScore:
    """Confidence evaluation details for a single candidate character encoding."""

    encoding: str
    confidence: float
    strict_decode_passed: bool
    common_cjk_ratio: float
    replacement_char_ratio: float


@dataclass(frozen=True, slots=True)
class EncodingDetectionResult:
    """Final encoding resolution metadata for a source text file."""

    selected_encoding: str
    detected_bom: str | None
    encoding_source: EncodingSourceKind
    confidence: float
    candidates: tuple[CandidateScore, ...]
    has_literal_replacement_warning: bool = False


def canonicalize_encoding_name(encoding: str) -> str:
    """Validate and normalize an explicit encoding name."""
    key = encoding.strip().lower()
    if key in _ENCODING_ALIASES:
        return _ENCODING_ALIASES[key]
    try:
        info = codecs.lookup(key)
    except LookupError as exc:
        raise UsageOrConfigError(f"Unknown character encoding: {encoding!r}") from exc
    return info.name


def detect_bom(prefix: bytes) -> tuple[str | None, str | None]:
    """Inspect leading file magic bytes for UTF BOM signatures.

    Returns ``(bom_label, codec_name)``. Rejects UTF-32 explicitly in 1.0.
    """
    if prefix.startswith(b"\xff\xfe\x00\x00") or prefix.startswith(b"\x00\x00\xfe\xff"):
        raise EncodingBlockedError(
            "UTF-32 BOM detected; please convert the file to UTF-8 or GB18030.",
            error_code="UNSUPPORTED_UTF32_BOM",
            byte_offset=0,
        )
    if prefix.startswith(b"\xef\xbb\xbf"):
        return ("UTF-8-BOM", "utf-8-sig")
    if prefix.startswith(b"\xff\xfe"):
        return ("UTF-16LE-BOM", "utf-16-le")
    if prefix.startswith(b"\xfe\xff"):
        return ("UTF-16BE-BOM", "utf-16-be")
    return (None, None)


def _read_sample_windows(
    path: Path, window_bytes: int = SAMPLE_WINDOW_BYTES
) -> list[tuple[int, int, bytes, int]]:
    """Read head, middle, and tail byte windows: returns list of (start, end, data, file_size)."""
    file_size = path.stat().st_size
    if file_size == 0:
        return [(0, 0, b"", 0)]

    with path.open("rb") as fh:
        if file_size <= window_bytes * 3:
            raw = fh.read()
            return [(0, len(raw), raw, file_size)]

        windows: list[tuple[int, int, bytes, int]] = []
        # 1. Head
        fh.seek(0)
        head = fh.read(window_bytes)
        windows.append((0, len(head), head, file_size))

        # 2. Middle
        mid_start = max(0, (file_size // 2) - (window_bytes // 2))
        fh.seek(mid_start)
        mid = fh.read(window_bytes)
        windows.append((mid_start, mid_start + len(mid), mid, file_size))

        # 3. Tail
        tail_start = max(0, file_size - window_bytes)
        fh.seek(tail_start)
        tail = fh.read(window_bytes)
        windows.append((tail_start, tail_start + len(tail), tail, file_size))
        return windows


def _try_decode_utf8_window(start: int, end: int, data: bytes, file_size: int) -> str | None:
    """Strictly decode a UTF-8 sample window while tolerating mid-character window cuts."""
    view = data
    if start > 0:
        # Skip up to 3 leading UTF-8 continuation bytes (10xxxxxx)
        skip = 0
        while skip < min(3, len(view)) and (view[skip] & 0xC0) == 0x80:
            skip += 1
        view = view[skip:]

    decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
    is_eof = end >= file_size
    try:
        return decoder.decode(view, final=is_eof)
    except UnicodeDecodeError:
        return None


def _score_decoded_text_plausibility(text: str) -> tuple[float, float, int, int]:
    """Return ``(common_cjk_ratio, replacement_ratio, non_ascii_count, control_count)``."""
    if not text:
        return (1.0, 0.0, 0, 0)

    total_len = len(text)
    non_ascii = 0
    common_hits = 0
    replacements = 0
    illegal_controls = 0

    for ch in text:
        code = ord(ch)
        if ch == "\ufffd":
            replacements += 1
            non_ascii += 1
        elif code < 0x20 and ch not in ("\n", "\r", "\t"):
            illegal_controls += 1
        elif code >= 0x80:
            non_ascii += 1
            if ch in COMMON_PLAUSIBLE_SET:
                common_hits += 1
            elif 0x3000 <= code <= 0x303F or 0xFF00 <= code <= 0xFFEF:
                # Fullwidth forms and standard CJK symbols
                common_hits += 1

    common_ratio = (common_hits / non_ascii) if non_ascii > 0 else 1.0
    replacement_ratio = replacements / total_len
    return (common_ratio, replacement_ratio, non_ascii, illegal_controls)


def _try_decode_gb18030_window(start: int, end: int, data: bytes, file_size: int) -> str | None:
    """Strictly decode a GB18030 window, testing phase offsets 0..3 when start > 0."""
    is_eof = end >= file_size
    candidate_offsets = (0,) if start == 0 else (0, 1, 2, 3)

    best_text: str | None = None
    best_ratio = -1.0

    for skip in candidate_offsets:
        if skip >= len(data):
            continue
        decoder = codecs.getincrementaldecoder("gb18030")(errors="strict")
        try:
            decoded = decoder.decode(data[skip:], final=is_eof)
        except UnicodeDecodeError:
            continue
        common_ratio, repl_ratio, _, controls = _score_decoded_text_plausibility(decoded)
        phase_quality = common_ratio - repl_ratio * 5.0 - (0.5 if controls > 0 else 0.0)
        if phase_quality > best_ratio:
            best_ratio = phase_quality
            best_text = decoded

    return best_text


def _evaluate_candidate(
    encoding: str,
    windows: list[tuple[int, int, bytes, int]],
) -> CandidateScore:
    decoded_parts: list[str] = []
    for start, end, data, file_size in windows:
        if encoding == "utf-8":
            part = _try_decode_utf8_window(start, end, data, file_size)
        else:
            part = _try_decode_gb18030_window(start, end, data, file_size)
        if part is None:
            return CandidateScore(
                encoding=encoding,
                confidence=0.0,
                strict_decode_passed=False,
                common_cjk_ratio=0.0,
                replacement_char_ratio=0.0,
            )
        decoded_parts.append(part)

    combined = "".join(decoded_parts)
    common_ratio, repl_ratio, non_ascii, illegal_controls = _score_decoded_text_plausibility(
        combined
    )

    control_penalty = min(0.60, 0.15 * illegal_controls) if illegal_controls > 0 else 0.0

    repl_penalty = min(0.70, repl_ratio * 100.0)

    if non_ascii == 0:
        # Pure ASCII is valid in both, but UTF-8 is the canonical modern default
        base = 0.96 if encoding == "utf-8" else 0.72
    else:
        # UTF-8 multibyte bit-patterns have very low accidental validity on non-UTF-8 data
        structural_prior = 0.30 if encoding == "utf-8" else 0.12
        base = structural_prior + (1.0 - structural_prior) * common_ratio
        # When common CJK ratio is severely low (< 0.50), penalize heavily (Mojibake trap)
        if common_ratio < 0.50:
            base *= 0.55

    confidence = max(0.0, min(1.0, round(base - control_penalty - repl_penalty, 4)))
    return CandidateScore(
        encoding=encoding,
        confidence=confidence,
        strict_decode_passed=True,
        common_cjk_ratio=round(common_ratio, 4),
        replacement_char_ratio=round(repl_ratio, 6),
    )


def detect_file_encoding(
    path: Path,
    *,
    explicit_encoding: str = "auto",
) -> EncodingDetectionResult:
    """Detect or validate file encoding with strict confidence & ambiguity gates."""
    if not path.exists() or not path.is_file():
        raise UsageOrConfigError(f"Source file does not exist: {path}")

    with path.open("rb") as fh:
        prefix = fh.read(4)

    bom_label, bom_codec = detect_bom(prefix)

    # 1. Explicit user-specified encoding
    if explicit_encoding.strip().lower() not in ("", "auto"):
        chosen = canonicalize_encoding_name(explicit_encoding)
        # Upgrade utf-8 to utf-8-sig transparently if UTF-8 BOM is present
        if chosen == "utf-8" and bom_codec == "utf-8-sig":
            chosen = "utf-8-sig"
        return EncodingDetectionResult(
            selected_encoding=chosen,
            detected_bom=bom_label,
            encoding_source="user_specified",
            confidence=1.0,
            candidates=(
                CandidateScore(
                    encoding=chosen,
                    confidence=1.0,
                    strict_decode_passed=True,
                    common_cjk_ratio=1.0,
                    replacement_char_ratio=0.0,
                ),
            ),
        )

    # 2. Deterministic BOM match
    if bom_codec is not None:
        return EncodingDetectionResult(
            selected_encoding=bom_codec,
            detected_bom=bom_label,
            encoding_source="bom",
            confidence=1.0,
            candidates=(
                CandidateScore(
                    encoding=bom_codec,
                    confidence=1.0,
                    strict_decode_passed=True,
                    common_cjk_ratio=1.0,
                    replacement_char_ratio=0.0,
                ),
            ),
        )

    # 3. Empty file defaults cleanly to UTF-8
    windows = _read_sample_windows(path)
    if len(windows) == 1 and windows[0][3] == 0:
        utf8_empty = CandidateScore("utf-8", 1.0, True, 1.0, 0.0)
        return EncodingDetectionResult(
            selected_encoding="utf-8",
            detected_bom=None,
            encoding_source="auto_high_confidence",
            confidence=1.0,
            candidates=(utf8_empty,),
        )

    # 4. Multi-window confidence evaluation across UTF-8 and GB18030
    scored = sorted(
        [
            _evaluate_candidate("utf-8", windows),
            _evaluate_candidate("gb18030", windows),
        ],
        key=lambda item: item.confidence,
        reverse=True,
    )
    top1, top2 = scored[0], scored[1]
    margin = round(top1.confidence - top2.confidence, 4)

    if not top1.strict_decode_passed:
        raise EncodingBlockedError(
            f"All candidate encodings failed strict sample decoding for '{path.name}'. "
            "Please inspect the file or specify --encoding explicitly.",
            error_code="ENCODING_ALL_CANDIDATES_FAILED",
            details={
                "candidates": [{"encoding": c.encoding, "confidence": c.confidence} for c in scored]
            },
        )

    if top1.confidence < HIGH_CONFIDENCE_THRESHOLD or margin < MIN_CONFIDENCE_MARGIN:
        raise EncodingBlockedError(
            f"Ambiguous or low-confidence encoding detection for '{path.name}' "
            f"(top={top1.encoding}:{top1.confidence:.2f}, "
            f"runner_up={top2.encoding}:{top2.confidence:.2f}, margin={margin:.2f}). "
            "Please specify --encoding explicitly.",
            error_code="ENCODING_AMBIGUOUS_OR_LOW_CONFIDENCE",
            details={
                "top_encoding": top1.encoding,
                "top_confidence": top1.confidence,
                "runner_up_encoding": top2.encoding,
                "runner_up_confidence": top2.confidence,
                "margin": margin,
            },
        )

    has_repl_warn = top1.replacement_char_ratio >= CORRUPT_REPLACEMENT_WARN_RATIO
    return EncodingDetectionResult(
        selected_encoding=top1.encoding,
        detected_bom=None,
        encoding_source="auto_high_confidence",
        confidence=top1.confidence,
        candidates=tuple(scored),
        has_literal_replacement_warning=has_repl_warn,
    )


__all__ = [
    "COMMON_CJK_CHARS",
    "COMMON_CJK_PUNCT",
    "CORRUPT_REPLACEMENT_WARN_RATIO",
    "HIGH_CONFIDENCE_THRESHOLD",
    "MIN_CONFIDENCE_MARGIN",
    "SAMPLE_WINDOW_BYTES",
    "CandidateScore",
    "EncodingDetectionResult",
    "EncodingSourceKind",
    "canonicalize_encoding_name",
    "detect_bom",
    "detect_file_encoding",
]

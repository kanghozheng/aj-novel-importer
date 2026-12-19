"""Text normalization pure functions (stdlib-only, zero third-party imports)."""

from __future__ import annotations

import re
import unicodedata
from typing import Final

_MULTI_BLANK_LINE_RE: Final[re.Pattern[str]] = re.compile(r"\n{3,}")
_TRAILING_HORIZONTAL_WS: Final[str] = " \t\u3000"


def strip_leading_bom(text: str) -> str:
    """Strip a leading UTF-8/UTF-16 decoded BOM character (U+FEFF) if present."""
    if text.startswith("\ufeff"):
        return text[1:]
    return text


def normalize_line_endings(text: str) -> str:
    """Convert CRLF and lone CR line endings to canonical LF."""
    if "\r" not in text:
        return text
    return text.replace("\r\n", "\n").replace("\r", "\n")


def normalize_for_fingerprint(text: str) -> str:
    """Produce canonical semantic text for ``normalized_sha256`` computation.

    Invariants:
    1. Strips leading ``U+FEFF`` BOM.
    2. Applies Unicode ``NFC`` (never ``NFKC``, preserving fullwidth CJK punctuation).
    3. Unifies ``CRLF`` / ``CR`` to ``LF``.
    4. Strips trailing horizontal whitespace on every line.
    5. Trims leading/trailing blank lines and collapses 3+ consecutive newlines into 2.
    """
    cleaned = strip_leading_bom(text)
    cleaned = unicodedata.normalize("NFC", cleaned)
    cleaned = normalize_line_endings(cleaned)
    lines = [line.rstrip(_TRAILING_HORIZONTAL_WS) for line in cleaned.split("\n")]
    joined = "\n".join(lines).strip("\n")
    return _MULTI_BLANK_LINE_RE.sub("\n\n", joined)


def extract_non_whitespace_chars(text: str) -> str:
    """Return all visible non-whitespace characters (excluding U+FEFF BOM) in order."""
    return "".join(ch for ch in text if not ch.isspace() and ch != "\ufeff")


__all__ = [
    "extract_non_whitespace_chars",
    "normalize_for_fingerprint",
    "normalize_line_endings",
    "strip_leading_bom",
]

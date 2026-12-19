"""Four-layer SHA-256 provenance fingerprints and streaming non-whitespace hasher (stdlib-only)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from aj_novel_importer.core.normalizer import (
    extract_non_whitespace_chars,
    normalize_for_fingerprint,
)


@dataclass(frozen=True, slots=True)
class ChapterFingerprints:
    """Orthogonal SHA-256 fingerprints for a single exported chapter or front_matter."""

    raw_slice_sha256: str
    chapter_sha256: str
    normalized_sha256: str


def sha256_bytes(data: bytes) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_utf8(text: str) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of UTF-8 encoded text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_normalized_sha256(text: str) -> str:
    """Compute ``normalized_sha256`` invariant to CRLF/LF flips and trailing whitespace."""
    canonical = normalize_for_fingerprint(text)
    return sha256_utf8(canonical)


def compute_chapter_fingerprints(
    *,
    raw_slice_bytes: bytes,
    exported_utf8_bytes: bytes,
    decoded_text: str,
) -> ChapterFingerprints:
    """Compute L2 (raw slice), L3 (exported file), and L4 (normalized semantic) fingerprints."""
    return ChapterFingerprints(
        raw_slice_sha256=sha256_bytes(raw_slice_bytes),
        chapter_sha256=sha256_bytes(exported_utf8_bytes),
        normalized_sha256=compute_normalized_sha256(decoded_text),
    )


def compute_config_fingerprint(payload: Mapping[str, object]) -> str:
    """Compute deterministic SHA-256 fingerprint of a normalized configuration mapping."""
    canonical_json = json.dumps(
        dict(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return sha256_utf8(canonical_json)


def compute_batch_fingerprint(chapter_normalized_hashes: Sequence[str]) -> str:
    """Derive composite batch fingerprint from ordered chapter ``normalized_sha256`` values."""
    return sha256_utf8("\n".join(chapter_normalized_hashes))


class NonWhitespaceStreamHasher:
    """Incremental SHA-256 hasher over visible non-whitespace characters for conservation audits."""

    __slots__ = ("_char_count", "_hasher")

    def __init__(self) -> None:
        self._hasher = hashlib.sha256()
        self._char_count = 0

    @property
    def char_count(self) -> int:
        return self._char_count

    def update_text(self, text: str) -> int:
        visible = extract_non_whitespace_chars(text)
        if visible:
            self._hasher.update(visible.encode("utf-8"))
            self._char_count += len(visible)
        return len(visible)

    def hexdigest(self) -> str:
        return self._hasher.hexdigest()


__all__ = [
    "ChapterFingerprints",
    "NonWhitespaceStreamHasher",
    "compute_batch_fingerprint",
    "compute_chapter_fingerprints",
    "compute_config_fingerprint",
    "compute_normalized_sha256",
    "sha256_bytes",
    "sha256_utf8",
]

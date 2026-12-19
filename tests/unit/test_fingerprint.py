"""Unit tests for four-layer provenance fingerprints and CRLF/NFC stability."""

from __future__ import annotations

import unicodedata

from aj_novel_importer.analysis.fingerprint import (
    NonWhitespaceStreamHasher,
    compute_batch_fingerprint,
    compute_chapter_fingerprints,
    compute_config_fingerprint,
    compute_normalized_sha256,
    sha256_bytes,
)
from aj_novel_importer.core.normalizer import normalize_for_fingerprint


def test_normalized_sha256_remains_stable_across_crlf_bom_and_trailing_spaces() -> None:
    lf_text = "第一章 破晓\n\n晨光微熹，山间雾气渐散。\n少年背起长剑。"
    crlf_dirty = (
        "\ufeff第一章 破晓   \r\n\r\n\r\n"
        "晨光微熹，山间雾气渐散。\t\u3000\r\n"
        "少年背起长剑。  \r\n\r\n"
    )

    assert sha256_bytes(lf_text.encode("utf-8")) != sha256_bytes(crlf_dirty.encode("utf-8"))
    assert compute_normalized_sha256(lf_text) == compute_normalized_sha256(crlf_dirty)


def test_nfc_normalization_preserves_fullwidth_chinese_punctuation() -> None:
    # Fullwidth punctuation and fullwidth digits MUST NOT collapse under NFC (unlike NFKC)
    text = "“第１章：风起！”——（测试）"
    normalized = normalize_for_fingerprint(text)
    assert "１" in normalized
    assert "：" in normalized
    assert "！" in normalized
    assert "（" in normalized

    # Decomposed vs composed Latin accent characters must unify under NFC
    nfd_cafe = unicodedata.normalize("NFD", "Café 咖啡馆")
    nfc_cafe = unicodedata.normalize("NFC", "Café 咖啡馆")
    assert nfd_cafe != nfc_cafe
    assert compute_normalized_sha256(nfd_cafe) == compute_normalized_sha256(nfc_cafe)


def test_chapter_config_batch_and_stream_hashers() -> None:
    decoded = "第一章 归途\r\n风雪兼程。\r\n"
    gbk_raw = decoded.encode("gbk")
    utf8_exported = decoded.replace("\r\n", "\n").encode("utf-8")

    fps = compute_chapter_fingerprints(
        raw_slice_bytes=gbk_raw,
        exported_utf8_bytes=utf8_exported,
        decoded_text=decoded,
    )
    assert fps.raw_slice_sha256 != fps.chapter_sha256
    assert fps.normalized_sha256 == compute_normalized_sha256("第一章 归途\n风雪兼程。")

    cfg_h1 = compute_config_fingerprint({"b": 2, "a": 1})
    cfg_h2 = compute_config_fingerprint({"a": 1, "b": 2})
    assert cfg_h1 == cfg_h2

    b_hash = compute_batch_fingerprint([fps.normalized_sha256])
    assert len(b_hash) == 64

    h_whole = NonWhitespaceStreamHasher()
    h_whole.update_text(decoded)
    h_parts = NonWhitespaceStreamHasher()
    h_parts.update_text("第一章   归途\n")
    h_parts.update_text("\t风雪兼程。")
    assert h_whole.hexdigest() == h_parts.hexdigest()
    assert h_whole.char_count == h_parts.char_count

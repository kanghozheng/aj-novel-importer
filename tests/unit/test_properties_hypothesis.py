"""Hypothesis property-based invariant tests P1 through P5 (Specification Section 7.2)."""

from __future__ import annotations

import itertools
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from aj_novel_importer.analysis.batching import BatchableChapterUnit, plan_chapter_batches
from aj_novel_importer.analysis.capacity import evaluate_capacity
from aj_novel_importer.analysis.fingerprint import (
    NonWhitespaceStreamHasher,
    compute_chapter_fingerprints,
    compute_config_fingerprint,
    compute_normalized_sha256,
    sha256_bytes,
    sha256_utf8,
)
from aj_novel_importer.analysis.statistics import (
    LineEndingAccumulator,
    compute_text_statistics,
)
from aj_novel_importer.analysis.validator import (
    LedgerSegmentEntry,
    verify_segment_ownership_ledger,
)
from aj_novel_importer.config import ImportConfig, ProfileKind, StorageLayoutPreferenceKind
from aj_novel_importer.contracts import (
    BatchPlan,
    CapacityReport,
    ChapterRecord,
    ImportManifest,
    OutlineCoverageSpec,
    ProjectMetadata,
    SegmentIntegrityReport,
    SourceFileMetadata,
)
from aj_novel_importer.core.numbering import (
    build_chapter_rel_path,
    int_to_chinese_numeral,
    mint_chapter_id,
    parse_chapter_number,
)
from aj_novel_importer.core.reader import (
    BinaryLineStreamReader,
    StreamLine,
    decode_raw_slice_strict,
    read_exact_byte_slice,
)
from aj_novel_importer.core.splitter import split_stream_pass1

_SAFE_CJK_SENTENCES = (
    "山风吹过青石古道，松涛阵阵作响。",
    "少年收起残剑，转身望向灯火通明的城池。",
    "“第一章讲的是太祖起兵的往事，”掌柜低声说道。",
    "夜色渐深，书房内的烛火摇曳不定。",
    "江湖路远，唯有一诺千金不可轻弃。",
)


@st.composite
def synthetic_novel_payloads(draw: st.DrawFn) -> tuple[bytes, str]:
    """Generate randomized multi-volume/multi-chapter Chinese novels in UTF-8/BOM/GB18030."""
    encoding = draw(st.sampled_from(["utf-8", "utf-8-sig", "gb18030"]))
    include_front = draw(st.booleans())
    num_volumes = draw(st.integers(min_value=0, max_value=2))
    chapters_per_group = draw(st.integers(min_value=1, max_value=4))

    lines: list[str] = []
    if include_front:
        lines.append("本书前导简介：风起云涌的江湖纪事。")
        lines.append("")

    groups = max(1, num_volumes)
    for vol_idx in range(1, groups + 1):
        if num_volumes > 0:
            lines.append(f"第{int_to_chinese_numeral(vol_idx)}卷 卷名{vol_idx}")
            lines.append("")

        for ch_idx in range(1, chapters_per_group + 1):
            use_cn = draw(st.booleans())
            num_label = int_to_chinese_numeral(ch_idx) if use_cn else str(ch_idx)
            lines.append(f"第{num_label}章 标题{vol_idx}_{ch_idx}")
            para_count = draw(st.integers(min_value=1, max_value=3))
            for _ in range(para_count):
                lines.append(draw(st.sampled_from(_SAFE_CJK_SENTENCES)))
            lines.append("")

    # Randomize line endings per line between LF and CRLF
    joined_parts: list[str] = []
    for line in lines:
        sep = draw(st.sampled_from(["\n", "\r\n"]))
        joined_parts.append(line + sep)
    full_text = "".join(joined_parts)

    codec = "utf-8" if encoding == "utf-8-sig" else encoding
    raw_bytes = full_text.encode(codec)
    if encoding == "utf-8-sig":
        raw_bytes = b"\xef\xbb\xbf" + raw_bytes
    return (raw_bytes, encoding)


def _run_in_memory_etl_pipeline(
    source_file: Path,
    encoding: str,
    cfg: ImportConfig,
) -> ImportManifest:
    """Execute the full pure-stdlib core + analysis pipeline and build ImportManifest."""
    raw_file_bytes = source_file.read_bytes()
    source_sha = sha256_bytes(raw_file_bytes)

    source_non_ws = NonWhitespaceStreamHasher()
    ending_acc = LineEndingAccumulator()

    def _instrumented_lines() -> Iterator[StreamLine]:
        for sline in BinaryLineStreamReader(source_file, encoding=encoding, chunk_size=256):
            source_non_ws.update_text(sline.text)
            ending_acc.observe(sline.ending)
            yield sline

    plan = split_stream_pass1(_instrumented_lines())
    has_volumes = any(seg.volume_index is not None for seg in plan.segments)
    formal_chap_count = sum(1 for seg in plan.segments if seg.owner_kind == "chapter_body")

    cap_eval = evaluate_capacity(
        total_source_bytes=len(raw_file_bytes),
        total_non_ws_chars=plan.total_non_ws_chars,
        total_chapters=formal_chap_count,
        has_volumes=has_volumes,
        storage_layout_preference=cfg.storage_layout_preference,
    )

    exported_non_ws = NonWhitespaceStreamHasher()
    ledger_entries: list[LedgerSegmentEntry] = []
    chapter_records: list[ChapterRecord] = []
    batch_units: list[BatchableChapterUnit] = []

    seq_counter = 0
    mint_ordinal = 0
    total_raw_chars = 0
    total_cjk_chars = 0

    for seg_idx, seg in enumerate(plan.segments, start=1):
        raw_slice = read_exact_byte_slice(source_file, seg.byte_start, seg.byte_end)
        decoded = decode_raw_slice_strict(
            raw_slice,
            encoding=encoding,
            is_file_start=(seg.byte_start == 0),
        )

        if seg.owner_kind == "volume_header":
            vis_count = exported_non_ws.update_text(decoded)
            ledger_entries.append(
                LedgerSegmentEntry(
                    segment_id=f"seg_{seg_idx:04d}",
                    owner_kind="volume_header",
                    owner_id=f"vol_{seg.volume_index}",
                    line_start=seg.line_start,
                    line_end=seg.line_end,
                    byte_start=seg.byte_start,
                    byte_end=seg.byte_end,
                    non_ws_char_count=vis_count,
                )
            )
            continue

        if seg.owner_kind == "front_matter" and seg.non_ws_char_count == 0:
            ledger_entries.append(
                LedgerSegmentEntry(
                    segment_id=f"seg_{seg_idx:04d}",
                    owner_kind="front_matter",
                    owner_id=None,
                    line_start=seg.line_start,
                    line_end=seg.line_end,
                    byte_start=seg.byte_start,
                    byte_end=seg.byte_end,
                    non_ws_char_count=0,
                )
            )
            continue

        if seg.owner_kind == "front_matter":
            ch_id = mint_chapter_id(0)
            seq_idx = 0
        else:
            seq_counter += 1
            mint_ordinal += 1
            ch_id = mint_chapter_id(mint_ordinal)
            seq_idx = seq_counter

        exported_bytes = decoded.encode("utf-8")
        vis_count = exported_non_ws.update_text(decoded)
        stats = compute_text_statistics(decoded)
        total_raw_chars += stats.raw_char_count
        total_cjk_chars += stats.cjk_char_count
        fps = compute_chapter_fingerprints(
            raw_slice_bytes=raw_slice,
            exported_utf8_bytes=exported_bytes,
            decoded_text=decoded,
        )
        rel_path = build_chapter_rel_path(
            seq_index=seq_idx,
            raw_chapter_no=seg.raw_chapter_no,
            clean_title=seg.clean_title,
            chapter_ext=cfg.chapter_ext,
            volume_index=seg.volume_index,
            raw_volume_label=seg.raw_volume_label,
            storage_layout=cap_eval.storage_layout,
            total_chapters=max(1, formal_chap_count),
        )
        sec_kind = seg.section_kind if seg.section_kind is not None else "chapter"
        rec = ChapterRecord(
            chapter_id=ch_id,
            seq_index=seq_idx,
            section_kind=sec_kind,
            volume_index=seg.volume_index,
            raw_volume_label=seg.raw_volume_label,
            raw_chapter_no=seg.raw_chapter_no,
            parsed_chapter_num=seg.parsed_chapter_num,
            raw_title=seg.raw_title,
            clean_title=seg.clean_title,
            rel_path=rel_path,
            line_start=seg.line_start,
            line_end=seg.line_end,
            byte_start=seg.byte_start,
            byte_end=seg.byte_end,
            raw_char_count=stats.raw_char_count,
            cjk_char_count=stats.cjk_char_count,
            raw_slice_sha256=fps.raw_slice_sha256,
            chapter_sha256=fps.chapter_sha256,
            normalized_sha256=fps.normalized_sha256,
            heading_confidence=seg.heading_confidence,
        )
        chapter_records.append(rec)
        batch_units.append(
            BatchableChapterUnit(
                chapter_id=ch_id,
                seq_index=seq_idx,
                raw_char_count=stats.raw_char_count,
                cjk_char_count=stats.cjk_char_count,
                normalized_sha256=fps.normalized_sha256,
            )
        )
        ledger_entries.append(
            LedgerSegmentEntry(
                segment_id=f"seg_{seg_idx:04d}",
                owner_kind=seg.owner_kind,
                owner_id=ch_id,
                line_start=seg.line_start,
                line_end=seg.line_end,
                byte_start=seg.byte_start,
                byte_end=seg.byte_end,
                non_ws_char_count=vis_count,
            )
        )

    ledger_res = verify_segment_ownership_ledger(
        expected_total_bytes=len(raw_file_bytes),
        claimed_segments=ledger_entries,
        source_non_ws_sha256=source_non_ws.hexdigest(),
        exported_non_ws_sha256=exported_non_ws.hexdigest(),
        raise_on_failure=True,
    )
    planned_batches = plan_chapter_batches(batch_units, target_batch_chars=cfg.target_batch_chars)

    return ImportManifest(
        tool_version="1.0.0a1",
        import_id="imp_fixed",
        generated_at_utc=datetime(2026, 1, 1, tzinfo=UTC),
        config_fingerprint=compute_config_fingerprint(cfg.to_fingerprint_payload()),
        project_metadata=ProjectMetadata(
            project_name="prop_novel",
            profile=cfg.profile,
            chapter_ext=cfg.chapter_ext,
            immutable_evidence_dirs=["正文", "project_materials"],
            derived_workspace_dirs=["待确认", "审读"] if cfg.profile == "aj-novel" else [],
        ),
        outline_status=OutlineCoverageSpec(
            status="none",
            handover_mode="reverse_archiving",
        ),
        source_metadata=SourceFileMetadata(
            original_filename=source_file.name,
            byte_size=len(raw_file_bytes),
            source_sha256=source_sha,
            selected_encoding=encoding,
            encoding_source="user_specified",
            encoding_confidence=1.0,
            line_endings=ending_acc.snapshot().to_dict(),  # type: ignore[arg-type]
        ),
        capacity_report=CapacityReport(
            total_source_bytes=len(raw_file_bytes),
            total_project_bytes=len(raw_file_bytes),
            total_raw_chars=total_raw_chars,
            total_non_ws_chars=plan.total_non_ws_chars,
            total_cjk_chars=total_cjk_chars,
            total_chapters=len(chapter_records),
            storage_layout=cap_eval.storage_layout,
            capacity_tier=cap_eval.capacity_tier,
        ),
        integrity_report=SegmentIntegrityReport(
            byte_coverage_complete=ledger_res.byte_coverage_complete,
            total_accounted_bytes=ledger_res.total_accounted_bytes,
            unassigned_gap_bytes=ledger_res.unassigned_gap_bytes,
            front_matter_bytes=ledger_res.front_matter_bytes,
            volume_header_bytes=ledger_res.volume_header_bytes,
            chapter_body_bytes=ledger_res.chapter_body_bytes,
            source_non_ws_sha256=ledger_res.source_non_ws_sha256,
            exported_non_ws_sha256=ledger_res.exported_non_ws_sha256,
            content_conservation_verified=ledger_res.content_conservation_verified,
        ),
        chapters=chapter_records,
        batch_plans=[
            BatchPlan(
                batch_id=b.batch_id,
                target_batch_chars=b.target_batch_chars,
                seq_start=b.seq_start,
                seq_end=b.seq_end,
                chapter_ids=list(b.chapter_ids),
                chapter_count=b.chapter_count,
                total_raw_chars=b.total_raw_chars,
                total_cjk_chars=b.total_cjk_chars,
                is_oversized_single_chapter=b.is_oversized_single_chapter,
                batch_fingerprint=b.batch_fingerprint,
            )
            for b in planned_batches
        ],
    )


@given(payload=synthetic_novel_payloads())
def test_p1_segment_ownership_ledger_dual_conservation(
    payload: tuple[bytes, str],
) -> None:
    """P1: Arbitrary multi-volume/multi-encoding novels conserve 100% bytes & visible chars."""
    raw_bytes, encoding = payload
    with tempfile.TemporaryDirectory() as tmpdir:
        src = Path(tmpdir) / "synthetic.txt"
        src.write_bytes(raw_bytes)
        manifest = _run_in_memory_etl_pipeline(src, encoding, ImportConfig())

        assert manifest.integrity_report is not None
        assert manifest.integrity_report.unassigned_gap_bytes == 0
        assert manifest.integrity_report.byte_coverage_complete is True
        assert manifest.integrity_report.total_accounted_bytes == len(raw_bytes)
        assert manifest.integrity_report.content_conservation_verified is True


@given(
    payload=synthetic_novel_payloads(),
    profile=st.sampled_from(["aj-novel", "generic"]),
    target_chars=st.integers(min_value=40, max_value=2_000),
    layout_pref=st.sampled_from(["auto", "flat", "volume_partitioned", "bucket_partitioned"]),
)
def test_p2_deterministic_idempotency_under_identical_inputs(
    payload: tuple[bytes, str],
    profile: ProfileKind,
    target_chars: int,
    layout_pref: StorageLayoutPreferenceKind,
) -> None:
    """P2: Repeated runs over identical input bytes and config yield identical manifests."""
    raw_bytes, encoding = payload
    cfg = ImportConfig(
        profile=profile,
        target_batch_chars=target_chars,
        storage_layout_preference=layout_pref,
    )
    with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
        f1 = Path(tmp1) / "book.txt"
        f2 = Path(tmp2) / "book.txt"
        f1.write_bytes(raw_bytes)
        f2.write_bytes(raw_bytes)

        m1 = _run_in_memory_etl_pipeline(f1, encoding, cfg)
        m2 = _run_in_memory_etl_pipeline(f2, encoding, cfg)
        assert m1.model_dump() == m2.model_dump()


@given(
    paragraphs=st.lists(
        st.text(
            alphabet="天地玄黄宇宙洪荒日月盈昃辰宿列张剑道修行12345ABCD，。！？",
            min_size=1,
            max_size=40,
        ),
        min_size=1,
        max_size=12,
    ),
    add_bom=st.booleans(),
    trailing_ws=st.sampled_from(["", " ", "  \t", "\u3000 "]),
    newline_style=st.sampled_from(["\n", "\r\n", "\r"]),
)
def test_p3_normalized_sha256_line_ending_invariance_and_mutation_sensitivity(
    paragraphs: list[str],
    add_bom: bool,
    trailing_ws: str,
    newline_style: str,
) -> None:
    """P3: normalized_sha256 is invariant to BOM/CRLF/trailing spaces, sensitive to 1-char edit."""
    clean_lf = "\n".join(paragraphs)
    perturbed = ("\ufeff" if add_bom else "") + newline_style.join(
        p + trailing_ws for p in paragraphs
    )

    base_digest = compute_normalized_sha256(clean_lf)
    assert compute_normalized_sha256(perturbed) == base_digest
    assert compute_normalized_sha256(clean_lf + "终") != base_digest


@given(
    numbers=st.lists(st.integers(min_value=1, max_value=99_999), min_size=1, max_size=15),
    raw_titles=st.lists(
        st.sampled_from(
            [
                "CON",
                "aux",
                "NUL",
                "COM1",
                "第一章: 迷雾? <测试>|*...",
                "初入江湖",
                "初入江湖...",
                "   ",
            ]
        ),
        min_size=1,
        max_size=20,
    ),
    ext=st.sampled_from(["md", "txt"]),
)
def test_p4_chinese_numeral_round_trip_and_case_insensitive_path_uniqueness(
    numbers: list[int],
    raw_titles: list[str],
    ext: str,
) -> None:
    """P4: Chinese numerals round-trip accurately and Windows NTFS paths never collide."""
    for n in numbers:
        cn = int_to_chinese_numeral(n)
        assert parse_chapter_number(f"第{cn}章") == n
        assert parse_chapter_number(f"Chapter {n}") == n

    rel_paths: list[str] = []
    for seq_idx, title in enumerate(raw_titles, start=1):
        vol_idx = ((seq_idx - 1) % 2) + 1
        rel = build_chapter_rel_path(
            seq_index=seq_idx,
            raw_chapter_no="第一章",
            clean_title=title,
            chapter_ext=ext,  # type: ignore[arg-type]
            volume_index=vol_idx,
            raw_volume_label=f"第{vol_idx}卷",
            storage_layout="volume_partitioned",
            total_chapters=len(raw_titles),
        )
        rel_paths.append(rel)
        for part in rel.split("/"):
            assert not part.endswith((".", " "))

    lowered = [p.lower() for p in rel_paths]
    assert len(set(lowered)) == len(rel_paths)


@given(
    char_sizes=st.lists(st.integers(min_value=0, max_value=80_000), min_size=1, max_size=40),
    target_chars=st.integers(min_value=500, max_value=35_000),
)
def test_p5_dynamic_batch_partition_completeness_and_bounds(
    char_sizes: list[int],
    target_chars: int,
) -> None:
    """P5: Batches partition all chapters in order without violating multi-chapter upper bound."""
    units = [
        BatchableChapterUnit(
            chapter_id=f"ch_{idx:04d}",
            seq_index=idx,
            raw_char_count=sz,
            cjk_char_count=sz // 2,
            normalized_sha256=sha256_utf8(f"{idx}:{sz}"),
        )
        for idx, sz in enumerate(char_sizes, start=1)
    ]
    batches = plan_chapter_batches(units, target_batch_chars=target_chars)

    flattened_ids = [cid for b in batches for cid in b.chapter_ids]
    assert flattened_ids == [u.chapter_id for u in units]
    assert sum(b.total_raw_chars for b in batches) == sum(char_sizes)

    for prev_b, curr_b in itertools.pairwise(batches):
        assert prev_b.seq_end < curr_b.seq_start

    for batch in batches:
        if batch.chapter_count > 1:
            assert batch.total_raw_chars <= target_chars
            assert batch.is_oversized_single_chapter is False
        if batch.total_raw_chars > target_chars:
            assert batch.chapter_count == 1
            assert batch.is_oversized_single_chapter is True

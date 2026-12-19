"""Unit tests for Pydantic v2 data contracts and all four review revisions."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from aj_novel_importer.analysis.fingerprint import sha256_utf8
from aj_novel_importer.contracts import (
    BatchPlan,
    CapacityReport,
    ChapterDiffEntry,
    ChapterRecord,
    CorrectionConfig,
    ExcludeHeadingRule,
    ForceHeadingRule,
    ImportManifest,
    IncrementalDiffReport,
    MaterialRecord,
    OutlineCoverageSpec,
    ProjectMetadata,
    SegmentIntegrityReport,
    SourceFileMetadata,
    VolumeOutlineCoverage,
)

DUMMY_HASH = sha256_utf8("dummy")


def _make_chapter(
    *,
    chapter_id: str = "ch_0001",
    seq_index: int = 1,
    section_kind: str = "chapter",
    byte_start: int = 0,
    byte_end: int = 100,
    line_start: int = 1,
    line_end: int = 10,
    raw_chars: int = 50,
) -> ChapterRecord:
    return ChapterRecord(
        chapter_id=chapter_id,
        seq_index=seq_index,
        section_kind=section_kind,  # type: ignore[arg-type]
        raw_title="第一章 标题",
        clean_title="标题",
        rel_path=f"正文/{seq_index:04d}_标题.md",
        line_start=line_start,
        line_end=line_end,
        byte_start=byte_start,
        byte_end=byte_end,
        raw_char_count=raw_chars,
        cjk_char_count=40,
        raw_slice_sha256=DUMMY_HASH,
        chapter_sha256=DUMMY_HASH,
        normalized_sha256=DUMMY_HASH,
        heading_confidence=0.95,
    )


def test_review_revision_3_chapter_record_cross_field_bounds() -> None:
    """ChapterRecord must strictly enforce byte_end > byte_start and line_end >= line_start."""
    valid = _make_chapter(byte_start=10, byte_end=11, line_start=5, line_end=5)
    assert valid.byte_end == 11

    # Zero-byte span (byte_end == byte_start) rejected
    with pytest.raises(ValidationError):
        _make_chapter(byte_start=50, byte_end=50)

    # Inverted byte span rejected
    with pytest.raises(ValidationError):
        _make_chapter(byte_start=60, byte_end=50)

    # Inverted line span rejected
    with pytest.raises(ValidationError):
        _make_chapter(line_start=12, line_end=11)

    # front_matter must have seq_index == 0; chapter must have seq_index >= 1
    with pytest.raises(ValidationError):
        _make_chapter(chapter_id="ch_0000_front_matter", seq_index=1, section_kind="front_matter")
    with pytest.raises(ValidationError):
        _make_chapter(chapter_id="ch_0001", seq_index=0, section_kind="chapter")


def test_review_revision_2_chapter_id_decoupled_from_seq_index_after_insertion() -> None:
    """Mid-book insertion shifts seq_index while preserving historical stable chapter_ids."""
    ch1 = _make_chapter(chapter_id="ch_0001", seq_index=1, byte_start=0, byte_end=100)
    # Newly inserted chapter minted as ch_0501 at seq_index=2
    ch_inserted = _make_chapter(chapter_id="ch_0501", seq_index=2, byte_start=100, byte_end=200)
    # Historical ch_0002 shifted to seq_index=3 without changing its chapter_id
    ch2_shifted = _make_chapter(chapter_id="ch_0002", seq_index=3, byte_start=200, byte_end=300)

    manifest = ImportManifest(
        tool_version="1.0.0a1",
        import_id="imp_test_001",
        generated_at_utc=datetime.now(UTC),
        config_fingerprint=DUMMY_HASH,
        project_metadata=ProjectMetadata(
            project_name="test_book",
            profile="aj-novel",
            chapter_ext="md",
            immutable_evidence_dirs=["正文", "project_materials"],
            derived_workspace_dirs=["待确认", "审读"],
        ),
        outline_status=OutlineCoverageSpec(
            status="partial",
            volume_coverage=[
                VolumeOutlineCoverage(volume_index=1, has_author_outline=False),
                VolumeOutlineCoverage(
                    volume_index=2,
                    has_author_outline=True,
                    linked_material_ids=["mat_0001"],
                ),
            ],
            handover_mode="hybrid_reconstruct_and_align",
        ),
        source_metadata=SourceFileMetadata(
            original_filename="novel.txt",
            byte_size=300,
            source_sha256=DUMMY_HASH,
            selected_encoding="utf-8",
            encoding_source="auto_high_confidence",
            encoding_confidence=0.98,
            line_endings={"crlf": 0, "lf": 30, "cr": 0},
        ),
        capacity_report=CapacityReport(
            total_source_bytes=300,
            total_project_bytes=300,
            total_raw_chars=150,
            total_non_ws_chars=120,
            total_cjk_chars=120,
            total_chapters=3,
            storage_layout="flat",
            capacity_tier="normal",
        ),
        integrity_report=SegmentIntegrityReport(
            byte_coverage_complete=True,
            total_accounted_bytes=300,
            unassigned_gap_bytes=0,
            front_matter_bytes=0,
            volume_header_bytes=0,
            chapter_body_bytes=300,
            source_non_ws_sha256=DUMMY_HASH,
            exported_non_ws_sha256=DUMMY_HASH,
            content_conservation_verified=True,
        ),
        chapters=[ch1, ch_inserted, ch2_shifted],
        batch_plans=[
            BatchPlan(
                batch_id="batch_0001",
                target_batch_chars=30_000,
                seq_start=1,
                seq_end=3,
                chapter_ids=["ch_0001", "ch_0501", "ch_0002"],
                chapter_count=3,
                total_raw_chars=150,
                total_cjk_chars=120,
                is_oversized_single_chapter=False,
                batch_fingerprint=DUMMY_HASH,
            )
        ],
    )

    # Round-trip JSON serialization must preserve decoupled IDs
    dumped = manifest.model_dump_json()
    restored = ImportManifest.model_validate_json(dumped)
    assert [c.chapter_id for c in restored.chapters] == ["ch_0001", "ch_0501", "ch_0002"]
    assert [c.seq_index for c in restored.chapters] == [1, 2, 3]


def test_material_anti_assumption_and_correction_conflict_validators() -> None:
    with pytest.raises(ValidationError):
        MaterialRecord(
            material_id="mat_0001",
            material_type="outline",
            inferred_type_hint="outline",
            user_confirmed_type=False,  # Forbidden promotion of heuristic!
            original_filename="大纲.md",
            rel_path="project_materials/mat_0001_大纲.md",
            source_sha256=DUMMY_HASH,
            file_size=128,
            import_status="imported",
        )

    with pytest.raises(ValidationError):
        MaterialRecord(
            material_id="mat_0002",
            material_type="unconfirmed",
            user_confirmed_type=True,
            original_filename="大纲.md",
            rel_path="project_materials/mat_0002_大纲.md",
            source_sha256=DUMMY_HASH,
            file_size=128,
            import_status="imported",
        )

    with pytest.raises(ValidationError):
        MaterialRecord(
            material_id="mat_0003",
            material_type="unconfirmed",
            user_confirmed_type=False,
            original_filename="大纲.md",
            rel_path=None,  # Missing required rel_path for 'imported'
            source_sha256=DUMMY_HASH,
            file_size=128,
            import_status="imported",
        )

    with pytest.raises(ValidationError):
        MaterialRecord(
            material_id="mat_0004",
            material_type="unconfirmed",
            user_confirmed_type=False,
            original_filename="大纲_副本.md",
            rel_path=None,
            source_sha256=DUMMY_HASH,
            file_size=128,
            import_status="deduplicated_alias",
            duplicate_of_material_id=None,  # Required for deduplicated_alias
        )

    with pytest.raises(ValidationError):
        MaterialRecord(
            material_id="mat_0005",
            material_type="unconfirmed",
            user_confirmed_type=False,
            original_filename="大纲.md",
            rel_path="project_materials/mat_0005_大纲.md",
            source_sha256=DUMMY_HASH,
            file_size=128,
            import_status="imported",
            duplicate_of_material_id="mat_0001",  # Forbidden when status != deduplicated_alias
        )

    with pytest.raises(ValidationError):
        CorrectionConfig(
            target_source_sha256=DUMMY_HASH,
            force_headings=[
                ForceHeadingRule(rule_id="r1", line_no=42, expected_line_snippet="第1章")
            ],
            exclude_headings=[
                ExcludeHeadingRule(rule_id="r2", line_no=42, expected_line_snippet="第1章")
            ],
        )


def test_review_revision_4_incremental_diff_prefilter_contract() -> None:
    report = IncrementalDiffReport(
        base_import_id="imp_0001",
        base_source_sha256=DUMMY_HASH,
        new_source_sha256=DUMMY_HASH,
        has_ambiguous_chapters=True,
        summary_counts={"ambiguous": 1},
        chapter_diffs=[
            ChapterDiffEntry(
                diff_status="ambiguous",
                old_chapter_id="ch_0010",
                new_chapter_id="ch_0011",
                match_tier="ambiguous_conflict",
                similarity_score=0.52,
            )
        ],
    )
    assert report.fuzzy_pool_prefilter_threshold == 200
    assert report.prefilter_applied is False

    with pytest.raises(ValidationError):
        IncrementalDiffReport(
            base_import_id="imp_0001",
            has_ambiguous_chapters=False,  # Contradicts ambiguous entry below
            summary_counts={"ambiguous": 1},
            chapter_diffs=[
                ChapterDiffEntry(
                    diff_status="ambiguous",
                    match_tier="ambiguous_conflict",
                )
            ],
        )

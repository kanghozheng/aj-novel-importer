"""End-to-end orchestration for preview, atomic streaming import, and offline check."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import yaml
from pydantic import ValidationError

from aj_novel_importer import __version__
from aj_novel_importer.adapters import (
    BaseProjectAdapter,
    get_project_adapter,
    render_import_report_markdown,
    resolve_safe_relative_path,
)
from aj_novel_importer.analysis.batching import BatchableChapterUnit, plan_chapter_batches
from aj_novel_importer.analysis.capacity import evaluate_capacity, sample_memory_usage_mb
from aj_novel_importer.analysis.fingerprint import (
    NonWhitespaceStreamHasher,
    compute_chapter_fingerprints,
    compute_config_fingerprint,
)
from aj_novel_importer.analysis.statistics import (
    LineEndingAccumulator,
    compute_text_statistics,
)
from aj_novel_importer.analysis.validator import (
    LedgerSegmentEntry,
    verify_segment_ownership_ledger,
)
from aj_novel_importer.config import ImportConfig, OutlineStatusKind
from aj_novel_importer.contracts import (
    BatchPlan,
    CapacityReport,
    ChapterRecord,
    DiagnosticIssue,
    EncodingCandidateScore,
    HandoverModeKind,
    ImportManifest,
    MaterialRecord,
    OutlineCoverageSpec,
    ProjectMetadata,
    SegmentIntegrityReport,
    SourceFileMetadata,
    SuspectedHeadingCandidate,
    VolumeOutlineCoverage,
)
from aj_novel_importer.core.encoding import detect_file_encoding
from aj_novel_importer.core.materials import ScannedMaterialItem, scan_project_materials
from aj_novel_importer.core.normalizer import extract_non_whitespace_chars
from aj_novel_importer.core.numbering import build_chapter_rel_path, mint_chapter_id
from aj_novel_importer.core.reader import (
    BinaryLineStreamReader,
    StreamLine,
    decode_raw_slice_strict,
    read_exact_byte_slice,
)
from aj_novel_importer.core.splitter import (
    HeadingRuleSpec,
    compile_custom_heading_rules,
    split_stream_pass1,
)
from aj_novel_importer.exceptions import IntegrityFailedError, UsageOrConfigError
from aj_novel_importer.services.corrections import (
    CorrectedSegmentPlan,
    LineAnchorSnapshot,
    apply_corrections_to_split_plan,
    collect_referenced_line_numbers,
    load_correction_config,
    wrap_unmodified_segments,
)
from aj_novel_importer.services.input_protection import check_input_overlap
from aj_novel_importer.services.recovery import (
    StagingTransaction,
    check_target_writable,
    inspect_recovery_artifacts,
)


@dataclass(frozen=True, slots=True)
class ImportExecutionResult:
    """Result container returned by ``preview_project`` and ``import_project``."""

    manifest: ImportManifest
    report_markdown: str
    dry_run: bool
    output_dir: Path | None


@dataclass(frozen=True, slots=True)
class CheckProjectResult:
    """Result container returned by ``check_project`` offline audit."""

    manifest: ImportManifest
    verified_chapter_count: int
    verified_material_count: int
    recovery_issues: tuple[DiagnosticIssue, ...]


def has_actionable_warnings(manifest: ImportManifest) -> bool:
    """Return True if the manifest records warnings relevant to ``--strict-warnings``."""
    if manifest.low_confidence_candidates:
        return True
    if manifest.capacity_report.capacity_tier == "soft_warning":
        return True
    if any(d.severity in ("warning", "error") for d in manifest.diagnostics):
        return True
    return any(m.import_status in ("skipped_unsupported", "failed") for m in manifest.materials)


def _validate_yaml_syntax(text: str) -> None:
    yaml.safe_load(text)


def _load_custom_rules_file(rules_path: Path) -> tuple[tuple[HeadingRuleSpec, ...], bool]:
    if not rules_path.exists() or not rules_path.is_file():
        raise UsageOrConfigError(f"Custom rules file does not exist: {rules_path}")
    ext = rules_path.suffix.lower()
    if ext not in (".json", ".yaml", ".yml"):
        raise UsageOrConfigError(
            f"Unsupported rules file format '{ext}'; expected .json, .yaml, or .yml."
        )
    try:
        raw_text = rules_path.read_text(encoding="utf-8-sig")
        loaded = json.loads(raw_text) if ext == ".json" else yaml.safe_load(raw_text)
    except (UnicodeDecodeError, json.JSONDecodeError, yaml.YAMLError) as exc:
        raise UsageOrConfigError(f"Failed to parse rules file '{rules_path}': {exc}") from exc

    include_defaults = True
    if isinstance(loaded, list):
        rule_items = loaded
    elif isinstance(loaded, dict):
        include_defaults = bool(loaded.get("include_default_rules", True))
        raw_rules = loaded.get("rules")
        if not isinstance(raw_rules, list):
            raise UsageOrConfigError(f"Rules file '{rules_path}' missing 'rules' list.")
        rule_items = raw_rules
    else:
        raise UsageOrConfigError(f"Rules file '{rules_path}' must be an object or list.")

    typed_items: list[dict[str, object]] = []
    for entry in rule_items:
        if not isinstance(entry, dict):
            raise UsageOrConfigError("Each custom heading rule entry must be a mapping.")
        typed_items.append(entry)

    return (compile_custom_heading_rules(typed_items), include_defaults)


def _resolve_outline_spec(
    configured_status: OutlineStatusKind,
    *,
    has_source: bool,
    scanned_materials: tuple[ScannedMaterialItem, ...],
    detected_volumes: list[tuple[int, str | None]],
) -> OutlineCoverageSpec:
    confirmed_outline_ids = [
        m.material_id
        for m in scanned_materials
        if m.user_confirmed_type
        and m.material_type == "outline"
        and m.import_status in ("imported", "deduplicated_alias")
    ]

    effective_status = configured_status
    if effective_status == "unknown" and not scanned_materials and has_source:
        effective_status = "none"

    if not has_source:
        handover: HandoverModeKind = "outline_only_bootstrap"
    elif effective_status == "complete":
        handover = "align_audit"
    elif effective_status == "partial":
        handover = "hybrid_reconstruct_and_align"
    elif effective_status == "none":
        handover = "reverse_archiving"
    else:
        handover = "confirm_outline_first"

    vol_cov: list[VolumeOutlineCoverage] = []
    if effective_status == "partial" and detected_volumes:
        for v_idx, v_label in detected_volumes:
            vol_cov.append(
                VolumeOutlineCoverage(
                    volume_index=v_idx,
                    raw_volume_label=v_label,
                    has_author_outline=bool(confirmed_outline_ids),
                    linked_material_ids=confirmed_outline_ids,
                )
            )

    return OutlineCoverageSpec(
        status=effective_status,
        volume_coverage=vol_cov,
        handover_mode=handover,
        strict_history_plan_separation=True,
    )


def _execute_pipeline(
    config: ImportConfig,
    *,
    staging_root: Path | None,
    adapter: BaseProjectAdapter,
    expected_staged_files: dict[str, tuple[int, str]] | None,
) -> tuple[ImportManifest, str]:
    if config.source_path is None and not config.material_paths:
        raise UsageOrConfigError("At least one of --source or --materials must be provided.")
    if config.source_path is None and config.corrections_path is not None:
        raise UsageOrConfigError("--corrections requires --source to be provided.")

    custom_rules: tuple[HeadingRuleSpec, ...] = ()
    include_defaults = True
    if config.rules_path is not None:
        custom_rules, include_defaults = _load_custom_rules_file(config.rules_path)

    correction_cfg = (
        load_correction_config(config.corrections_path)
        if config.corrections_path is not None
        else None
    )

    # 1. Scan & optionally stage auxiliary materials
    scanned_materials = scan_project_materials(
        config.material_paths,
        confirmed_types=dict(config.confirmed_material_types),
        default_confirmed_type=config.default_confirmed_material_type,
        yaml_validator=_validate_yaml_syntax,
    )
    total_materials_bytes = sum(
        m.file_size for m in scanned_materials if m.import_status == "imported"
    )

    diagnostics: list[DiagnosticIssue] = []
    material_records: list[MaterialRecord] = []
    for item in scanned_materials:
        if item.import_status == "imported" and staging_root is not None and item.rel_path:
            adapter.write_material_evidence(staging_root, item.rel_path, item.source_path)
            if expected_staged_files is not None:
                expected_staged_files[item.rel_path] = (item.file_size, item.source_sha256)
        elif item.import_status in ("skipped_unsupported", "failed"):
            diagnostics.append(
                DiagnosticIssue(
                    code=f"MATERIAL_{item.import_status.upper()}",
                    severity="warning",
                    message=(
                        f"Material '{item.original_filename}': "
                        f"{item.error_message or item.import_status}"
                    ),
                )
            )
        material_records.append(
            MaterialRecord(
                material_id=item.material_id,
                material_type=item.material_type,
                inferred_type_hint=item.inferred_type_hint,
                user_confirmed_type=item.user_confirmed_type,
                original_filename=item.original_filename,
                rel_path=item.rel_path,
                source_sha256=item.source_sha256,
                file_size=item.file_size,
                detected_encoding=item.detected_encoding,
                import_status=item.import_status,
                duplicate_of_material_id=item.duplicate_of_material_id,
            )
        )

    project_name = (
        config.output_dir.name
        if config.output_dir is not None
        else (config.source_path.stem if config.source_path is not None else "novel_project")
    )

    # 2. Pure materials-only bootstrap path (no narrative source file)
    if config.source_path is None:
        rss_mb, traced_mb = sample_memory_usage_mb()
        cap_eval = evaluate_capacity(
            total_source_bytes=0,
            total_materials_bytes=total_materials_bytes,
            soft_source_mb=config.soft_source_mb,
            max_source_mb=config.max_source_mb,
            soft_project_mb=config.soft_project_mb,
            max_project_mb=config.max_project_mb,
            soft_chapters=config.soft_chapters,
            max_chapters=config.max_chapters,
            memory_limit_mb=config.memory_limit_mb,
            large_file_policy=config.large_file_policy,
            storage_layout_preference=config.storage_layout_preference,
            bucket_partition_threshold=config.bucket_partition_threshold,
            observed_rss_mb=rss_mb,
            observed_tracemalloc_mb=traced_mb,
        )
        outline_spec = _resolve_outline_spec(
            config.outline_status,
            has_source=False,
            scanned_materials=scanned_materials,
            detected_volumes=[],
        )
        manifest = ImportManifest(
            tool_version=__version__,
            import_id=f"imp_{uuid.uuid4().hex[:12]}",
            generated_at_utc=datetime.now(UTC),
            config_fingerprint=compute_config_fingerprint(config.to_fingerprint_payload()),
            project_metadata=ProjectMetadata(
                project_name=project_name,
                profile=config.profile,
                chapter_ext=config.chapter_ext,
                immutable_evidence_dirs=adapter.immutable_evidence_dirs(),
                derived_workspace_dirs=adapter.derived_workspace_dirs(),
                external_template_applied=(config.template_dir is not None),
            ),
            outline_status=outline_spec,
            source_metadata=None,
            capacity_report=CapacityReport(
                total_source_bytes=0,
                total_project_bytes=cap_eval.total_project_bytes,
                total_raw_chars=0,
                total_non_ws_chars=0,
                total_cjk_chars=0,
                total_chapters=0,
                storage_layout=cap_eval.storage_layout,
                capacity_tier=cap_eval.capacity_tier,
                triggered_thresholds=list(cap_eval.triggered_thresholds),
                peak_rss_mb=cap_eval.peak_rss_mb,
                peak_tracemalloc_mb=cap_eval.peak_tracemalloc_mb,
            ),
            integrity_report=None,
            diagnostics=diagnostics,
            low_confidence_candidates=[],
            chapters=[],
            materials=material_records,
            batch_plans=[],
        )
        return (manifest, render_import_report_markdown(manifest))

    # 3. Narrative source fast pre-gate & encoding detection
    src_path = config.source_path
    if not src_path.exists() or not src_path.is_file():
        raise UsageOrConfigError(f"Source file does not exist: {src_path}")

    source_byte_size = src_path.stat().st_size
    # Early capacity fast-fail before full-stream scan
    evaluate_capacity(
        total_source_bytes=source_byte_size,
        total_materials_bytes=total_materials_bytes,
        soft_source_mb=config.soft_source_mb,
        max_source_mb=config.max_source_mb,
        soft_project_mb=config.soft_project_mb,
        max_project_mb=config.max_project_mb,
        soft_chapters=config.soft_chapters,
        max_chapters=config.max_chapters,
        memory_limit_mb=config.memory_limit_mb,
        large_file_policy=config.large_file_policy,
        storage_layout_preference=config.storage_layout_preference,
        bucket_partition_threshold=config.bucket_partition_threshold,
    )

    enc_res = detect_file_encoding(src_path, explicit_encoding=config.encoding)
    if enc_res.has_literal_replacement_warning:
        diagnostics.append(
            DiagnosticIssue(
                code="SOURCE_CONTAINS_LITERAL_REPLACEMENT_CHARS",
                severity="warning",
                message=(
                    "Source file already contains literal U+FFFD replacement characters "
                    "from historical external transcoding."
                ),
            )
        )

    # 4. Pass 1: single-pass SHA-256, non-ws hash, line endings, and 5-layer splitter
    file_sha_hasher = hashlib.sha256()
    source_non_ws_hasher = NonWhitespaceStreamHasher()
    ending_acc = LineEndingAccumulator()
    watched_lines = (
        collect_referenced_line_numbers(correction_cfg)
        if correction_cfg is not None
        else frozenset()
    )
    line_snapshots: dict[int, LineAnchorSnapshot] = {}

    def _pass1_stream() -> Iterator[StreamLine]:
        running_non_ws = 0
        for sline in BinaryLineStreamReader(src_path, encoding=enc_res.selected_encoding):
            file_sha_hasher.update(sline.raw_bytes)
            before_cnt = running_non_ws
            added_vis = source_non_ws_hasher.update_text(sline.text)
            running_non_ws += added_vis
            ending_acc.observe(sline.ending)
            if sline.line_no in watched_lines:
                line_snapshots[sline.line_no] = LineAnchorSnapshot(
                    line_no=sline.line_no,
                    byte_start=sline.byte_start,
                    byte_end=sline.byte_end,
                    raw_text=sline.text,
                    non_ws_before=before_cnt,
                    non_ws_after=running_non_ws,
                )
            yield sline

    raw_plan = split_stream_pass1(
        _pass1_stream(),
        custom_rules=custom_rules,
        include_default_rules=include_defaults,
    )
    source_sha256 = file_sha_hasher.hexdigest()

    for sp_diag in raw_plan.diagnostics:
        diagnostics.append(
            DiagnosticIssue(
                code=sp_diag.code,
                severity=sp_diag.severity,
                message=sp_diag.message,
                line_no=sp_diag.line_no,
                byte_offset=sp_diag.byte_offset,
            )
        )

    corrected_segments: tuple[CorrectedSegmentPlan, ...]
    if correction_cfg is not None:
        corrected_segments, suspected_items = apply_corrections_to_split_plan(
            raw_plan,
            correction_cfg,
            actual_source_sha256=source_sha256,
            line_snapshots=line_snapshots,
        )
    else:
        corrected_segments = wrap_unmodified_segments(raw_plan.segments)
        suspected_items = raw_plan.low_confidence_candidates

    # Determine chapter count & volume metadata prior to Pass 2
    exportable_chap_count = sum(
        1
        for seg in corrected_segments
        if seg.owner_kind == "chapter_body"
        or (seg.owner_kind == "front_matter" and seg.non_ws_char_count > 0)
    )
    formal_chap_count = sum(1 for seg in corrected_segments if seg.owner_kind == "chapter_body")
    detected_volumes: list[tuple[int, str | None]] = []
    seen_vol_indices: set[int] = set()
    for seg in corrected_segments:
        if seg.volume_index is not None and seg.volume_index not in seen_vol_indices:
            seen_vol_indices.add(seg.volume_index)
            detected_volumes.append((seg.volume_index, seg.raw_volume_label))

    pre_pass2_cap = evaluate_capacity(
        total_source_bytes=source_byte_size,
        total_materials_bytes=total_materials_bytes,
        total_non_ws_chars=raw_plan.total_non_ws_chars,
        total_chapters=exportable_chap_count,
        has_volumes=bool(detected_volumes),
        soft_source_mb=config.soft_source_mb,
        max_source_mb=config.max_source_mb,
        soft_project_mb=config.soft_project_mb,
        max_project_mb=config.max_project_mb,
        soft_chapters=config.soft_chapters,
        max_chapters=config.max_chapters,
        memory_limit_mb=config.memory_limit_mb,
        large_file_policy=config.large_file_policy,
        storage_layout_preference=config.storage_layout_preference,
        bucket_partition_threshold=config.bucket_partition_threshold,
    )

    # 5. Pass 2: Rolling single-chapter slice export, 4-layer hashes, and ledger audit
    exported_non_ws_hasher = NonWhitespaceStreamHasher()
    ledger_entries: list[LedgerSegmentEntry] = []
    chapter_records: list[ChapterRecord] = []
    batch_units: list[BatchableChapterUnit] = []

    seq_counter = 0
    mint_ordinal = 0
    total_raw_chars = 0
    total_cjk_chars = 0
    id_width = max(4, len(str(max(1, formal_chap_count))))

    for seg_idx, seg in enumerate(corrected_segments, start=1):
        raw_slice = read_exact_byte_slice(src_path, seg.byte_start, seg.byte_end)
        decoded = decode_raw_slice_strict(
            raw_slice,
            encoding=enc_res.selected_encoding,
            is_file_start=(seg.byte_start == 0),
        )

        if seg.owner_kind == "volume_header":
            vis_cnt = exported_non_ws_hasher.update_text(decoded)
            ledger_entries.append(
                LedgerSegmentEntry(
                    segment_id=f"seg_{seg_idx:04d}",
                    owner_kind="volume_header",
                    owner_id=f"vol_{seg.volume_index}",
                    line_start=seg.line_start,
                    line_end=seg.line_end,
                    byte_start=seg.byte_start,
                    byte_end=seg.byte_end,
                    non_ws_char_count=vis_cnt,
                )
            )
            continue

        actual_vis_chars = len(extract_non_whitespace_chars(decoded))
        if seg.owner_kind == "front_matter" and actual_vis_chars == 0:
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
            ch_id = mint_chapter_id(0, width=id_width)
            seq_idx = 0
        else:
            seq_counter += 1
            mint_ordinal += 1
            ch_id = mint_chapter_id(mint_ordinal, width=id_width)
            seq_idx = seq_counter

        exported_bytes = decoded.encode("utf-8")
        vis_cnt = exported_non_ws_hasher.update_text(decoded)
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
            chapter_ext=config.chapter_ext,
            volume_index=seg.volume_index,
            raw_volume_label=seg.raw_volume_label,
            storage_layout=pre_pass2_cap.storage_layout,
            total_chapters=max(1, formal_chap_count),
            bucket_size=config.bucket_size,
        )

        if staging_root is not None:
            adapter.write_chapter_evidence(staging_root, rel_path, exported_bytes)
            if expected_staged_files is not None:
                expected_staged_files[rel_path] = (len(exported_bytes), fps.chapter_sha256)

        sec_kind = seg.section_kind if seg.section_kind is not None else "chapter"
        chapter_records.append(
            ChapterRecord(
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
                applied_correction_ids=list(seg.applied_correction_ids),
            )
        )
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
                non_ws_char_count=vis_cnt,
            )
        )

    ledger_res = verify_segment_ownership_ledger(
        expected_total_bytes=source_byte_size,
        claimed_segments=ledger_entries,
        source_non_ws_sha256=source_non_ws_hasher.hexdigest(),
        exported_non_ws_sha256=exported_non_ws_hasher.hexdigest(),
        raise_on_failure=True,
    )

    rss_mb, traced_mb = sample_memory_usage_mb()
    final_cap = evaluate_capacity(
        total_source_bytes=source_byte_size,
        total_materials_bytes=total_materials_bytes,
        total_raw_chars=total_raw_chars,
        total_non_ws_chars=raw_plan.total_non_ws_chars,
        total_cjk_chars=total_cjk_chars,
        total_chapters=len(chapter_records),
        has_volumes=bool(detected_volumes),
        soft_source_mb=config.soft_source_mb,
        max_source_mb=config.max_source_mb,
        soft_project_mb=config.soft_project_mb,
        max_project_mb=config.max_project_mb,
        soft_chapters=config.soft_chapters,
        max_chapters=config.max_chapters,
        memory_limit_mb=config.memory_limit_mb,
        large_file_policy=config.large_file_policy,
        storage_layout_preference=config.storage_layout_preference,
        bucket_partition_threshold=config.bucket_partition_threshold,
        observed_rss_mb=rss_mb,
        observed_tracemalloc_mb=traced_mb,
    )

    for thresh in final_cap.triggered_thresholds:
        diagnostics.append(
            DiagnosticIssue(
                code="CAPACITY_SOFT_THRESHOLD_TRIGGERED",
                severity="warning",
                message=thresh,
            )
        )

    planned_batches = plan_chapter_batches(
        batch_units,
        target_batch_chars=config.target_batch_chars,
    )
    outline_spec = _resolve_outline_spec(
        config.outline_status,
        has_source=True,
        scanned_materials=scanned_materials,
        detected_volumes=detected_volumes,
    )

    manifest = ImportManifest(
        tool_version=__version__,
        import_id=f"imp_{uuid.uuid4().hex[:12]}",
        generated_at_utc=datetime.now(UTC),
        config_fingerprint=compute_config_fingerprint(config.to_fingerprint_payload()),
        project_metadata=ProjectMetadata(
            project_name=project_name,
            profile=config.profile,
            chapter_ext=config.chapter_ext,
            immutable_evidence_dirs=adapter.immutable_evidence_dirs(),
            derived_workspace_dirs=adapter.derived_workspace_dirs(),
            external_template_applied=(config.template_dir is not None),
        ),
        outline_status=outline_spec,
        source_metadata=SourceFileMetadata(
            original_filename=src_path.name,
            byte_size=source_byte_size,
            source_sha256=source_sha256,
            detected_bom=enc_res.detected_bom,
            selected_encoding=enc_res.selected_encoding,
            encoding_source=enc_res.encoding_source,
            encoding_confidence=enc_res.confidence,
            encoding_candidates=[
                EncodingCandidateScore(
                    encoding=c.encoding,
                    confidence=c.confidence,
                    strict_decode_passed=c.strict_decode_passed,
                    common_cjk_ratio=c.common_cjk_ratio,
                    replacement_char_ratio=c.replacement_char_ratio,
                )
                for c in enc_res.candidates
            ],
            line_endings=ending_acc.snapshot().to_dict(),  # type: ignore[arg-type]
        ),
        capacity_report=CapacityReport(
            total_source_bytes=final_cap.total_source_bytes,
            total_project_bytes=final_cap.total_project_bytes,
            total_raw_chars=final_cap.total_raw_chars,
            total_non_ws_chars=final_cap.total_non_ws_chars,
            total_cjk_chars=final_cap.total_cjk_chars,
            total_chapters=final_cap.total_chapters,
            storage_layout=final_cap.storage_layout,
            capacity_tier=final_cap.capacity_tier,
            triggered_thresholds=list(final_cap.triggered_thresholds),
            peak_rss_mb=final_cap.peak_rss_mb,
            peak_tracemalloc_mb=final_cap.peak_tracemalloc_mb,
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
        diagnostics=diagnostics,
        low_confidence_candidates=[
            SuspectedHeadingCandidate(
                line_no=s.line_no,
                byte_start=s.byte_start,
                raw_line_preview=s.raw_line_preview,
                confidence=s.confidence,
                rejection_reasons=list(s.rejection_reasons),
            )
            for s in suspected_items
        ],
        chapters=chapter_records,
        materials=material_records,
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
    return (manifest, render_import_report_markdown(manifest))


def preview_project(config: ImportConfig) -> ImportExecutionResult:
    """Execute read-only pre-flight preview with zero disk side effects."""
    adapter = get_project_adapter(config.profile)
    manifest, report_md = _execute_pipeline(
        config,
        staging_root=None,
        adapter=adapter,
        expected_staged_files=None,
    )
    return ImportExecutionResult(
        manifest=manifest,
        report_markdown=report_md,
        dry_run=True,
        output_dir=config.output_dir,
    )


def import_project(config: ImportConfig) -> ImportExecutionResult:
    """Execute full streaming import with staging verification and atomic commit."""
    if config.output_dir is None:
        raise UsageOrConfigError("--output directory is required for 'import'.")

    check_input_overlap(config, config.output_dir, directory=True)
    target_dir = config.output_dir.resolve()
    check_target_writable(target_dir, force=config.force)
    adapter = get_project_adapter(config.profile)

    if config.dry_run:
        # Review Revision #4: pure read-only computation, zero staging directory creation
        if config.template_dir is not None and (
            not config.template_dir.exists() or not config.template_dir.is_dir()
        ):
            raise UsageOrConfigError(
                f"--template-dir does not exist or is not a directory: {config.template_dir}"
            )
        manifest, report_md = _execute_pipeline(
            config,
            staging_root=None,
            adapter=adapter,
            expected_staged_files=None,
        )
        return ImportExecutionResult(
            manifest=manifest,
            report_markdown=report_md,
            dry_run=True,
            output_dir=target_dir,
        )

    expected_files: dict[str, tuple[int, str]] = {}
    with StagingTransaction(target_dir, force=config.force) as tx:
        adapter.initialize_skeleton(tx.staging_dir, template_dir=config.template_dir)
        manifest, report_md = _execute_pipeline(
            config,
            staging_root=tx.staging_dir,
            adapter=adapter,
            expected_staged_files=expected_files,
        )
        adapter.write_manifest_and_report(tx.staging_dir, manifest, report_md)
        tx.verify_staged_files(expected_files)
        tx.commit()

    return ImportExecutionResult(
        manifest=manifest,
        report_markdown=report_md,
        dry_run=False,
        output_dir=target_dir,
    )


def check_project(project_dir: Path) -> CheckProjectResult:
    """Audit an initialized project directory for schema validity and evidence tampering."""
    if not project_dir.exists() or not project_dir.is_dir():
        raise UsageOrConfigError(f"Project directory does not exist: {project_dir}")

    resolved_root = project_dir.resolve()
    recovery_issues = tuple(inspect_recovery_artifacts(resolved_root))

    manifest_path = resolved_root / "import_manifest.json"
    if not manifest_path.exists() or not manifest_path.is_file():
        raise IntegrityFailedError(
            f"Missing import_manifest.json in '{resolved_root}'.",
            error_code="MANIFEST_MISSING",
        )

    try:
        raw_manifest = manifest_path.read_text(encoding="utf-8")
        manifest = ImportManifest.model_validate_json(raw_manifest)
    except (OSError, UnicodeDecodeError, ValidationError) as exc:
        raise IntegrityFailedError(
            f"Corrupted or invalid import_manifest.json: {exc}",
            error_code="MANIFEST_INVALID",
        ) from exc

    # Verify immutable evidence directories exist
    for ev_dir in manifest.project_metadata.immutable_evidence_dirs:
        ev_path = resolve_safe_relative_path(resolved_root, ev_dir)
        if not ev_path.exists() or not ev_path.is_dir():
            raise IntegrityFailedError(
                f"Required immutable evidence directory missing: '{ev_dir}'.",
                error_code="EVIDENCE_DIR_MISSING",
            )

    # Re-hash every chapter file against chapter_sha256
    verified_chapters = 0
    for ch in manifest.chapters:
        ch_file = resolve_safe_relative_path(resolved_root, ch.rel_path)
        if not ch_file.exists() or not ch_file.is_file():
            raise IntegrityFailedError(
                f"Missing chapter evidence file '{ch.rel_path}' ({ch.chapter_id}).",
                error_code="CHAPTER_EVIDENCE_MISSING",
            )
        actual_sha = hashlib.sha256(ch_file.read_bytes()).hexdigest()
        if actual_sha != ch.chapter_sha256:
            raise IntegrityFailedError(
                f"Tampered chapter evidence detected in '{ch.rel_path}' ({ch.chapter_id}): "
                f"expected SHA-256 {ch.chapter_sha256[:12]}.., got {actual_sha[:12]}..",
                error_code="CHAPTER_EVIDENCE_TAMPERED",
            )
        verified_chapters += 1

    # Re-hash every imported/aliased material file against source_sha256
    verified_materials = 0
    for mat in manifest.materials:
        if mat.import_status not in ("imported", "deduplicated_alias") or not mat.rel_path:
            continue
        mat_file = resolve_safe_relative_path(resolved_root, mat.rel_path)
        if not mat_file.exists() or not mat_file.is_file():
            raise IntegrityFailedError(
                f"Missing material evidence file '{mat.rel_path}' ({mat.material_id}).",
                error_code="MATERIAL_EVIDENCE_MISSING",
            )
        data = mat_file.read_bytes()
        actual_sha = hashlib.sha256(data).hexdigest()
        if len(data) != mat.file_size or actual_sha != mat.source_sha256:
            raise IntegrityFailedError(
                f"Tampered material evidence detected in '{mat.rel_path}' ({mat.material_id}).",
                error_code="MATERIAL_EVIDENCE_TAMPERED",
            )
        verified_materials += 1

    return CheckProjectResult(
        manifest=manifest,
        verified_chapter_count=verified_chapters,
        verified_material_count=verified_materials,
        recovery_issues=recovery_issues,
    )


__all__ = [
    "CheckProjectResult",
    "ImportExecutionResult",
    "check_project",
    "has_actionable_warnings",
    "import_project",
    "preview_project",
]

# Engineering Problem Discovery & Verification Archive

All 10 engineering cases below follow the standardized **7-part schema** (`Problem / Root Cause / Impact / Solution / Trade-off / Verification / Remaining Risk`). Every case is backed by real, passing automated tests in this repository.

---

## Case 01: Multi-Encoding Mojibake Misclassification & Late-Stream Byte Corruption
- **Problem**: Chinese TXT novels frequently lack BOMs. Valid UTF-8 byte streams can accidentally decode under `GB18030` without throwing errors (producing rare archaic Mojibake characters), while concatenated files may contain clean ASCII/UTF-8 headers followed by GBK or corrupt trailing bytes.
- **Root Cause**: Single-window head-only `try/except UnicodeDecodeError` sniffing combined with `errors="replace"` silently hides decoding corruption.
- **Impact**: Irreversible garbled text enters the immutable evidence store, inducing downstream AI hallucinations.
- **Solution**: Head/middle/tail `3 × 64 KiB` phase-aligned sampling in `core/encoding.py`, scoring strict decode survival, `U+FFFD` replacement ratio, illegal control chars, and GB2312 Level-1 common CJK character plausibility. Low-confidence/ambiguous candidates block with Exit Code `3`. Full-stream Pass 1 and Pass 2 enforce `errors="strict"` and pinpoint exact line number, byte offset, and context hex.
- **Trade-off**: Refuses "best-effort" silent ingestion of damaged files in exchange for 100% clean evidence guarantees.
- **Verification**: `tests/unit/test_encoding.py` (`test_detect_utf8_without_gb18030_mojibake_misclassification`, `test_detect_gbk_and_reject_utf8_misclassification`, `test_multi_window_sampling_catches_ascii_header_plus_gbk_tail`, `test_low_confidence_rare_chars_or_corrupt_bytes_blocks_with_exit_3`), `tests/unit/test_reader.py::test_strict_stream_reader_pinpoints_exact_corrupt_byte_offset`.
- **Remaining Risk**: Extremely short texts or archaic rare-character manuscripts outside GB2312 Level-1 require explicit `--encoding`.

## Case 02: Dialogue Pseudo-Headings, TOC Clusters & Short-Chapter False Demotion *(Real Bug Caught & Fixed in Stage 2B)*
- **Problem**: Naive regex splitters cut prose dialogue (`"第一章讲的是前朝秘史"`) and leading 200-line Table-of-Contents blocks into broken pseudo-chapters. Conversely, during Stage 2B regression testing, an overly loose TOC gap threshold (`40` non-whitespace chars) mistakenly demoted **1,050 legitimate short chapters** (~20 chars each) into a TOC cluster!
- **Root Cause**: Single-line lexical matching lacks structural and global distribution context; meanwhile `TOC_MAX_GAP_NON_WS_CHARS = 40` confused short micro-chapters (which contain prose body text between headings) with bare TOC entries (which have `0` body chars between consecutive heading lines).
- **Impact**: False splits corrupt chapter counts and batch boundaries; over-aggressive TOC demotion collapsed the 1,050-chapter bucket-partitioning regression test from `bucket_partitioned` to `flat`.
- **Solution**: Five-layer state machine in `core/splitter.py` (lexical regex -> quote/verb/length/punctuation guard -> blank-line & sequence coherence -> IQR distribution & TOC clustering -> zero-silent-drop low-confidence candidate audit). Tightened `TOC_MAX_GAP_NON_WS_CHARS` from **`40` -> `4`**, distinguishing true bare TOC lists from short narrative chapters.
- **Trade-off**: Requires a lightweight Pass 1 scan before locking chapter boundaries so global distribution signals are available.
- **Verification**: `tests/unit/test_splitter.py` (`test_false_positive_dialogue_and_narrative_lines_are_blocked_and_audited`, `test_leading_toc_cluster_is_demoted_to_front_matter`), `tests/regression/test_edge_cases.py::test_over_1000_flat_chapters_automatically_trigger_bucket_partitioned_directories`, and `Corpus-2M` benchmarks with 200 injected TOC entries.
- **Remaining Risk**: Experimental one-line micro-chapters (`<= 4` visible chars) repeated 5+ times in a row may be demoted to candidates and require `--corrections`.

## Case 03: Multi-Volume Chapter Number Resets & Windows Illegal Path Failures
- **Problem**: Multi-volume novels routinely reset numbering back to "第一章" in every volume, and chapter titles often contain Windows-forbidden characters (`<>:"/\|?*`), trailing dots/spaces, or reserved device names (`CON`, `AUX`, `NUL`, `COM1`).
- **Root Cause**: Using raw display chapter numbers or unsanitized titles directly as output file paths.
- **Impact**: Later volumes silently overwrite earlier volumes; exports crash with `OSError` on Windows NTFS.
- **Solution**: 4D decoupling (`chapter_id`, `seq_index`, `volume_index`, `raw_chapter_no`) plus 5-step Windows path sanitization in `core/numbering.py`. Every physical filename begins with a unique zero-padded `{seq_index}_` prefix, while `raw_title` remains verbatim in `ImportManifest`.
- **Trade-off**: Disk filenames carry a numeric sorting prefix rather than bare original titles.
- **Verification**: `tests/unit/test_numbering.py` (`test_multi_volume_chapter_reset_never_collides_across_layouts_and_extensions`, `test_windows_filename_sanitization_pipeline`), `tests/unit/test_properties_hypothesis.py::test_p4_chinese_numeral_round_trip_and_case_insensitive_path_uniqueness`.
- **Remaining Risk**: Output paths nested inside extremely deep (>200-char) parent directories on Windows without long-path registry support may still approach Win32 `MAX_PATH`.

## Case 04: Memory Amplification on Multi-Million-Character Novels
- **Problem**: Full-file `read_text()`, regex splitting, normalization copies, and per-line Pydantic validation produce 8–15× memory amplification on large novels.
- **Root Cause**: Retaining full-book strings and heavy validated objects in heap memory simultaneously.
- **Impact**: High GC latency and risk of OOM under constrained budgets or batch runs.
- **Solution**: Pure-stdlib `core/` and `analysis/` (zero Pydantic imports verified by AST test), `64 KiB` chunked `BinaryLineStreamReader`, Pass 1 lightweight anchor retention, Pass 2 rolling single-chapter slice writes, and runtime `--memory-limit-mb` enforcement.
- **Trade-off**: Adds one OS-cached sequential read pass versus naive single-read full-memory loading.
- **Verification**: `tests/unit/test_architecture_boundaries.py::test_core_and_analysis_have_zero_forbidden_imports`, `tests/performance/test_smoke_500k.py`, and `engineering/benchmark-results.md` (500K / 1M / 2M / Stress-10K).
- **Remaining Risk**: A single unbroken chapter exceeding tens of megabytes with zero split boundaries still bounds Pass 2 memory to that single chapter's size.

## Case 05: Broken Byte-Offset Provenance & CRLF/LF Hash Churn
- **Problem**: Transcoding `GB18030 -> UTF-8` shifts byte lengths so character indices cannot `seek()` the original source file; cross-platform `CRLF <-> LF` changes invalidate naïve whole-file hashes across every unchanged chapter.
- **Root Cause**: Conflating physical source location, exported file integrity, and semantic text equality into one hash.
- **Impact**: Loss of exact source traceability and needless full-book re-processing downstream.
- **Solution**: Direct binary byte-slice tracking (`[byte_start, byte_end)`) plus 4-layer SHA-256 provenance (`source_sha256`, `raw_slice_sha256`, `chapter_sha256`, `normalized_sha256` via BOM-strip + `NFC` + LF + trailing whitespace trim). Preserves fullwidth CJK punctuation (never `NFKC`).
- **Trade-off**: Stores three SHA-256 hex digests per chapter record (~200 bytes extra JSON per chapter).
- **Verification**: `tests/unit/test_reader.py::test_streaming_reader_cross_chunk_crlf_and_multibyte_boundaries`, `tests/unit/test_fingerprint.py`, `tests/unit/test_properties_hypothesis.py::test_p3_normalized_sha256_line_ending_invariance_and_mutation_sensitivity`.
- **Remaining Risk**: Intentional halfwidth-to-fullwidth punctuation conversions represent visible character changes and legitimately update `normalized_sha256`.

## Case 06: Silent Text Drops at Segment Boundaries
- **Problem**: Standalone volume headers, pre-Chapter-1 prologues, or off-by-one split logic can silently drop lines between chapters; approximate word-count comparisons miss small drops hidden by line-ending normalization.
- **Root Cause**: Lack of complete byte-partition accounting and whitespace-independent stream hashing.
- **Impact**: Silent data loss violates the core trustworthiness contract of an ETL engine.
- **Solution**: **Segment Ownership Ledger** (`analysis/validator.py`) enforcing two hard gates before commit: (A) contiguous zero-gap partition over `[0, EOF)` (`unassigned_gap_bytes == 0`), and (B) exact `source_non_ws_sha256 == exported_non_ws_sha256`. Failure raises Exit Code `5` and rolls back staging.
- **Trade-off**: Every structural element (including whitespace-only `front_matter` and `volume_header`) must be explicitly registered in the ledger.
- **Verification**: `tests/unit/test_validator.py`, `tests/unit/test_properties_hypothesis.py::test_p1_segment_ownership_ledger_dual_conservation`.
- **Remaining Risk**: Pure whitespace count deltas are captured by `raw_slice_sha256` rather than the non-whitespace conservation hash.

## Case 07: Partial Overwrites & Windows File Locks During `--force` Updates
- **Problem**: Overwriting an existing project directory in place leaves corrupted half-new/half-old state if an error, interrupt, or Windows antivirus/editor file lock hits mid-write.
- **Root Cause**: Lack of isolated staging, post-write verification, and compensating rollback.
- **Impact**: Permanent corruption of existing evidence and downstream workspace notes.
- **Solution**: Same-volume `StagingTransaction` (`services/recovery.py`): `Stage` -> `Verify` (disk readback size + SHA-256) -> write `.aj_recovery_*.json` intent journal -> `Backup` -> `Commit`, with bounded backoff (`100ms -> 300ms -> 900ms`) for transient Windows `PermissionError` and automatic compensating backup restoration on commit failure.
- **Trade-off**: Temporarily requires ~2× disk space during `--force` swap until backup cleanup completes.
- **Verification**: `tests/integration/test_recovery.py` (`test_fault_injection_mid_stage_write_cleans_staging_and_preserves_old_project`, `test_fault_injection_commit_permission_error_triggers_compensating_backup_restore`, `test_transient_windows_permission_error_recovers_via_bounded_backoff_and_crash_journal_audit`).
- **Remaining Risk**: Power loss during the millisecond gap between the two directory `rename` calls cannot be made hardware-atomic on NTFS; `.aj_recovery_*.json` enables `check` to surface and guide manual recovery.

## Case 08: Author Plan Contaminating Occurred Story Facts
- **Problem**: Mixing outdated outlines with finished chapters—or promoting filename heuristics (`"大纲.md"`) as confirmed author intent—causes downstream AI tools to treat abandoned plans as occurred narrative facts.
- **Root Cause**: No physical separation or schema-level anti-assumption constraint between source narrative and auxiliary materials.
- **Impact**: Downstream continuity errors and false contradictions.
- **Solution**: Separate `正文/` from `project_materials/`; enforce Pydantic validator rejecting `user_confirmed_type=False` with any `material_type != "unconfirmed"`; deduplicate identical materials via SHA-256 aliases; emit explicit `OutlineCoverageSpec` (`complete | partial | none | unknown`) and `handover_mode`.
- **Trade-off**: Users must explicitly supply `--material-type` to promote materials out of `"unconfirmed"`.
- **Verification**: `tests/unit/test_materials.py`, `tests/unit/test_contracts.py::test_material_anti_assumption_and_correction_conflict_validators`, `tests/integration/test_materials_and_outline.py`.
- **Remaining Risk**: As a zero-LLM engine, the importer cannot semantically detect when a user explicitly confirms an outdated draft outline as `"outline"`.

## Case 09: Renumbering Avalanche & Split Contention in Incremental Re-Imports *(Real Algorithm Upgrade in Stage 2B)*
- **Problem**: Inserting 2 chapters at Chapter 50 shifts Chapter 51–200 headings to 53–202, breaking both `seq_index`-based matching and naïve full-chapter hashing (since the changed heading line alters `normalized_sha256`). Meanwhile, 1:2 chapter splits must not silently overwrite historical chapter bindings.
- **Root Cause**: Including volatile chapter-number prefixes in exact-match hashes and lacking reciprocal contention detection.
- **Impact**: Stage 2B's initial 200-chapter integration test showed `moved_or_renumbered = 0` after mid-book insertion instead of `159`!
- **Solution**: Added **Tier 1B renumber-invariant exact hash** (`clean_title` + body with first heading line stripped) in `services/incremental.py`, upgraded contention logic to **bidirectional Top-1 reciprocal matching** (flagging `1:N` splits, `N:1` merges, and `< 0.10` runner-up ties as `ambiguous`), and enforced `fuzzy_pool_prefilter_threshold = 200` anchor prefiltering to avoid $O(N^2)$ scaling.
- **Trade-off**: Complete rewrites (>65% text changed) combined with renamed titles conservatively drop to `deleted + added` or `ambiguous`.
- **Verification**: `tests/integration/test_incremental.py` (`test_200_chapter_mid_insertion_renumbering_edit_rename_delete_and_split_ambiguity`, `test_prefilter_guard_activates_when_unmatched_pool_exceeds_threshold`).
- **Remaining Risk**: Highly templated boilerplate chapters sharing >70% identical phrasing across chapters can create legitimate `N:1` merge contention (observed directly during Stage 2B test tuning).

## Case 10: Derived AI Notes Mutating Read-Only Evidence & License Contamination
- **Problem**: Downstream AI agents modifying exported chapters corrupt source provenance over iterations, while embedding third-party `CC BY-NC 4.0` prompt templates inside the importer would break MIT license purity.
- **Root Cause**: Missing read/write directory boundaries and coupling engine code to external workflow templates.
- **Impact**: Eroded evidence trustworthiness and licensing blockers for open-source distribution.
- **Solution**: Three-branch directory layout + offline `aj-novel-import check` hash audit (detects 1-byte tampering with Exit Code `5`) + 100% Clean-Room MIT implementation with optional runtime `--template-dir` mounting that blocks writes into `正文/`, `project_materials/`, or `import_manifest.json`.
- **Trade-off**: Default `aj-novel` placeholder files contain minimal MIT scaffolding rather than opinionated writing-methodology prompts.
- **Verification**: `tests/integration/test_adapters.py`, `tests/integration/test_cli_e2e.py::test_cli_exit_codes_for_usage_encoding_capacity_and_tampering`, `tests/unit/test_architecture_boundaries.py`.
- **Remaining Risk**: Files generated via a user-supplied external `--template-dir` inherit the license of that external template source.

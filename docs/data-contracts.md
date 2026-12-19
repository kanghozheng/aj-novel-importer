# Data Contracts Reference (`schema_version = "1.0.0"`)

All serialized contracts in `src/aj_novel_importer/contracts/` use **Pydantic v2** with `ConfigDict(extra="forbid", frozen=True)`. Unknown fields and post-construction mutations are strictly rejected.

## 1. `ImportManifest` (`import_manifest.json`)

| Field | Type | Constraints / Semantics |
| :--- | :--- | :--- |
| `schema_version` | `Literal["1.0.0"]` | Contract version tag for forward compatibility checks |
| `tool_version` | `str` | Package version that produced the manifest (`1.0.0`) |
| `import_id` | `str` | Unique identifier for this import run (`imp_<hex12>`) |
| `generated_at_utc` | `datetime` | UTC generation timestamp |
| `config_fingerprint` | `Sha256Hex` | Deterministic SHA-256 of normalized semantic ETL flags |
| `project_metadata` | `ProjectMetadata` | `profile` (`aj-novel`/`generic`), `chapter_ext` (`md`/`txt`), immutable vs derived dirs, `external_template_applied` |
| `outline_status` | `OutlineCoverageSpec` | `status` (`complete`/`partial`/`none`/`unknown`), per-volume coverage list, `handover_mode`, `strict_history_plan_separation` |
| `source_metadata` | `SourceFileMetadata \| None` | `None` in materials-only bootstrap; otherwise byte size, `source_sha256`, BOM, encoding scores, line ending counts |
| `capacity_report` | `CapacityReport` | Dual byte/character counts (`raw`, `non_ws`, `cjk`), `storage_layout`, `capacity_tier`, peak RSS/`tracemalloc` MB |
| `integrity_report` | `SegmentIntegrityReport \| None` | Required when `source_metadata` is present; enforces `unassigned_gap_bytes == 0` and exact non-whitespace hash equality |
| `diagnostics` | `list[DiagnosticIssue]` | Structured `info` / `warning` / `error` notices |
| `low_confidence_candidates` | `list[SuspectedHeadingCandidate]` | Audited pseudo-headings / low-confidence lines with `line_no`, `byte_start`, confidence, and rejection reasons |
| `chapters` | `list[ChapterRecord]` | Ordered by strictly ascending `seq_index` with non-overlapping `[byte_start, byte_end)` |
| `materials` | `list[MaterialRecord]` | Deduplicated, anti-assumption auxiliary material ledger |
| `batch_plans` | `list[BatchPlan]` | Chapter-atomic downstream batch recommendations (zero body text copied) |

### Key Cross-Field Invariants
- **`chapter_id` vs `seq_index` decoupling**: `chapter_id` values must be globally unique across `chapters`, but are **not** required to numerically equal `seq_index` so historical IDs survive mid-book insertions.
- **`ChapterRecord` physical bounds**: Strictly enforces `byte_end > byte_start`, `line_end >= line_start`, `seq_index == 0` iff `section_kind == "front_matter"`, and `cjk_char_count <= raw_char_count`.
- **`MaterialRecord` anti-assumption lock**: When `user_confirmed_type` is `False`, `material_type` **must** equal `"unconfirmed"`; filename guesses are stored solely in `inferred_type_hint`.
- **Conservation closure**: `total_accounted_bytes == front_matter_bytes + volume_header_bytes + chapter_body_bytes == source_metadata.byte_size`, `unassigned_gap_bytes == 0`, and `content_conservation_verified == True`.

## 2. `CorrectionConfig` (JSON / YAML)

| Field | Type | Validation / Safety Rule |
| :--- | :--- | :--- |
| `schema_version` | `Literal["1.0.0"]` | Schema tag |
| `target_source_sha256` | `Sha256Hex` | Must exactly match source file `source_sha256` (otherwise Exit Code `2`) |
| `force_headings` | `list[ForceHeadingRule]` | Dual-anchored by `line_no` + `expected_line_snippet` |
| `exclude_headings` | `list[ExcludeHeadingRule]` | Cannot share any `line_no` with `force_headings` |
| `merge_chapters` | `list[MergeChaptersRule]` | Enforces `from_heading_line_no > into_previous_heading_line_no` |
| `split_chapters` | `list[SplitChapterRule]` | `synthetic_title` is recorded in manifest metadata and filename **only**; never injected into exported raw chapter text |
| `metadata_overrides` | `list[MetadataOverrideRule]` | Overrides `volume_index`, `raw_volume_label`, `raw_chapter_no`, or `clean_title` |

## 3. `IncrementalDiffReport`

- Tracks `base_import_id`, `base_source_sha256`, `new_source_sha256`.
- Includes `fuzzy_pool_prefilter_threshold` (default `200`) and `prefilter_applied` flag for $O(N^2)$ protection.
- `chapter_diffs` classifies every chapter into:
  - `unchanged` (Tier 1A exact `normalized_sha256` + same `seq_index` & `raw_title`)
  - `moved_or_renumbered` (Tier 1A shifted slot, or Tier 1B exact `clean_title` + body hash ignoring changed chapter number prefix)
  - `modified` (Tier 2 title/anchor + 3-gram Jaccard `>= 0.60`, or Tier 3 body Jaccard `>= 0.80`)
  - `ambiguous` (Tier 4 gray zone `[0.35, 0.60)`, `1:N` split / `N:1` merge contention, or runner-up margin `< 0.10`)
  - `added` / `deleted`
- `material_diffs` compares auxiliary materials independently by filename & `source_sha256`.

## 4. Compatibility Policy
- Patch releases (`1.0.x`): backward-compatible bug fixes only; no breaking schema changes.
- Minor releases (`1.x.0`): additive optional fields with defaults only.
- Breaking changes require bumping `schema_version` major number (`2.0.0`).

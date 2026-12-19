# Changelog

All notable changes to `aj-novel-importer` are documented in this file following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-12-19

### Added
- **Pure-stdlib streaming ETL core (`core/`)**:
  - `encoding.py`: BOM detection, `3 × 64 KiB` (head/middle/tail) phase-aligned sampling, GB2312 Level-1 common CJK plausibility scoring, and ambiguity blocking (Exit Code `3`).
  - `reader.py`: `64 KiB` chunked `BinaryLineStreamReader` with exact `[byte_start, byte_end)` offsets, cross-chunk CRLF handling, UTF-16 BOM support, and zero-tolerance `strict` decoding.
  - `normalizer.py`: BOM-strip, Unicode `NFC` (preserving fullwidth CJK punctuation), LF unification, and trailing whitespace collapse.
  - `numbering.py`: Mixed Arabic / fullwidth / Chinese / Roman numeral parsing, 4D ID decoupling (`chapter_id`, `seq_index`, `volume_index`, `raw_chapter_no`), 5-step Windows path sanitization, and profile-decoupled `.md` / `.txt` path generation.
  - `splitter.py`: Five-layer chapter recognition state machine with dialogue/narrative guards, bare TOC cluster demotion (`TOC_MAX_GAP_NON_WS_CHARS = 4`), `front_matter` handling, custom regex rules, and zero-silent-drop low-confidence candidate auditing.
  - `materials.py`: `TXT / MD / JSON / YAML` validation, SHA-256 deduplication aliases, and anti-assumption `inferred_type_hint` isolation.
- **Pure-stdlib analysis layer (`analysis/`)**:
  - Dual byte/character/CJK statistics, 4-layer SHA-256 provenance fingerprints, Segment Ownership Ledger dual conservation verification (byte zero-gap + non-whitespace stream SHA-256), chapter-atomic dynamic batch planning, and 3-tier capacity/partition management (`flat` / `volume_partitioned` / `bucket_partitioned`).
- **Pydantic v2 strict data contracts (`contracts/`)**:
  - `ImportManifest`, `ChapterRecord`, `MaterialRecord`, `BatchPlan`, `SegmentIntegrityReport`, `CorrectionConfig`, and `IncrementalDiffReport` (`schema_version = "1.0.0"`).
- **Pluggable Clean-Room MIT adapters (`adapters/`)**:
  - `generic` (core ETL layer only, default `.txt`) and `aj-novel` (verbatim `.md` chapters + minimal MIT workspace placeholders + optional local `--template-dir` mount).
- **Orchestration & transaction services (`services/`)**:
  - Manual `CorrectionConfig` dual-anchor enforcement (`target_source_sha256` + `expected_line_snippet`) with non-mutating synthetic splits.
  - `Stage -> Verify -> Backup -> Commit` atomic publisher with `.aj_recovery_*.json` crash journals and bounded Windows file-lock backoff retries.
  - 4-tier multi-feature incremental diff engine (Tier 1A full hash, Tier 1B renumber-invariant hash, Tier 2/3 anchor + 3-gram Jaccard with `fuzzy_pool_prefilter_threshold = 200` guard, Tier 4 reciprocal Top-1 `ambiguous` contention isolation).
- **CLI (`aj-novel-import`)**: `preview`, `import`, and `check` subcommands with standardized exit codes `0 / 1 / 2 / 3 / 4 / 5 / 6 / 10`.
- **Verification & CI**:
  - Unit, integration, regression, and Hypothesis P1–P5 property-based tests (92% coverage).
  - Reproducible deterministic benchmark suite (`500K / 1M / 2M UTF-8 / 2M GB18030 / Stress-10K`) and 500K CI smoke gate.
  - Cross-platform GitHub Actions CI matrix (`ubuntu-latest` / `windows-latest` × Python `3.11` / `3.12`).

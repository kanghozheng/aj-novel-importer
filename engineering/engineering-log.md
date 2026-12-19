# Engineering Log

Chronological record of design revisions, real bugs caught during verification, and architectural refinements across Milestones 1 and 2.

---

## Milestone 1 — Architecture & Data Contract Specification
- Designed 9-chapter technical specification locking 1.0 MVP to zero-LLM, zero-DB, local-first Python 3.11+ ETL.
- Established three-branch governance (`正文/` immutable facts, `project_materials/` author intent, `待确认/`+`审读/` derived workspace).
- Selected `typer-slim` over `argparse` strictly confined to `cli.py`, keeping `core/` and `analysis/` pure Python stdlib.

### Architecture Review Revisions Adopted Before Coding
1. **Profile-decoupled chapter extension (`chapter_ext`)**: `--profile aj-novel` defaults to `.md` (100% verbatim raw text, zero added `# ` headers); `--profile generic` defaults to `.txt`.
2. **Permanent `chapter_id` vs `seq_index` decoupling**: Removed any validator requiring `chapter_id` numeric equality with `seq_index` so mid-book insertions preserve historical IDs.
3. **Hardened `ChapterRecord` bounds**: Enforced `byte_end > byte_start` and `line_end >= line_start` at schema level.
4. **Read-only `--dry-run` & `O(N^2)` prefilter guard**: Locked `dry_run=True` to zero staging writes and reserved `fuzzy_pool_prefilter_threshold = 200` on `IncrementalDiffReport`.

---

## Milestone 2 — Stage 2A (Core, Analysis, Contracts & Unit/Property Tests)
- Created isolated repository and local `.venv`; implemented `exceptions.py`, `config.py`, `core/*` (6 modules), `analysis/*` (5 modules), and `contracts/*` (4 Pydantic v2 modules).
- **Bug Caught & Fixed (Zero-Silent-Drop Layer 5)**: In `test_false_positive_dialogue_and_narrative_lines_are_blocked_and_audited`, dialogue line `"第一章讲的是太祖起兵的故事，"` scored below `0.35` after multiple Layer 2 penalties (`WRAPPED_IN_QUOTES` + `SENTENCE_PUNCTUATION_IN_HEADING`), causing the original `elif anc.score >= LOW_CANDIDATE_FLOOR` branch to omit it from `low_confidence_candidates`. Updated Layer 5 so **every** matched/probed line below `HIGH_HEADING_CONFIDENCE` is recorded with exact line number and rejection reasons.
- **Stage 2A Gate Result**: `ruff` exit 0, `mypy --strict` exit 0, `pytest tests/unit` 65/65 passed (including Hypothesis P1–P5), coverage 92%.

---

## Milestone 2 — Stage 2B (Adapters, Services, CLI, Integration & Regression Tests)
- Implemented `adapters/` (`base.py`, `generic.py`, `aj_novel.py`), `services/` (`corrections.py`, `recovery.py`, `incremental.py`, `importer.py`), `cli.py`, and `__main__.py`.
- Upgraded local `.venv` `setuptools` to `>= 77.0` to cleanly satisfy PEP 621 `license = "MIT"` and `license-files = ["LICENSE"]`.
- Fixed `mypy` strict errors (`MaterialDiffEntry.diff_status` literal annotation in `incremental.py`, `initialize_skeleton` base method contract in `base.py`) and Ruff `PTH105` (`os.replace` -> `Path.replace` in `recovery.py`).
- **Real Bug #1 Caught & Fixed (`TOC_MAX_GAP_NON_WS_CHARS`)**: `test_over_1000_flat_chapters_automatically_trigger_bucket_partitioned_directories` failed because `TOC_MAX_GAP_NON_WS_CHARS = 40` mistakenly demoted 1,050 legitimate ~20-char short chapters into a TOC cluster. Tightened threshold from `40` to `4` (bare TOC entries contain zero prose chars between headings).
- **Real Bug #2 Caught & Fixed (`Tier 1B` Renumber-Invariant Hashing & Bidirectional Contention)**: `test_200_chapter_mid_insertion_renumbering_edit_rename_delete_and_split_ambiguity` caught two gaps: (a) heading shifts (`第51章` -> `第53章`) altered full `normalized_sha256`, yielding `0` instead of `159` `moved_or_renumbered` hits; (b) unidirectional edge propagation over-flagged unrelated chapters as `ambiguous`. Added Tier 1B (`clean_title` + body minus heading line hash) and reciprocal Top-1 contention detection.
- **Stage 2B Gate Result**: `ruff` & `format` exit 0, `mypy --strict` exit 0, `pytest` 82/82 passed, coverage 92%, all CLI `--help` / `--version` smoke checks exit 0.

---

## Milestone 2 — Stage 2C (Real Benchmarks, Docs/ADRs, Examples, CI & Release v1.0.0)
- Bumped package version from `1.0.0a1` to `1.0.0`.
- Implemented deterministic benchmark suite (`tests/performance/benchmark_suite.py`, `SEED = 20260101`) and CI smoke gate (`test_smoke_500k.py`).
- Executed real cold-start subprocess benchmarks across `500K (UTF-8)`, `1M (UTF-8)`, `2M (UTF-8)`, `2M (GB18030)`, and `Stress-10K` (original summary archived in [legacy-summary.md](benchmarks/legacy-summary.md)).
- Generated `examples/sample-manifest/import_manifest.json` directly by invoking the real `aj-novel-import` CLI.
- Added GitHub Actions cross-platform matrix CI (`.github/workflows/ci.yml`), 4 ADRs, `docs/`, `engineering/`, `CHANGELOG.md`, and `README.md`.

## Benchmark protocol 2 · 2026-12-20

- A fixed integer seed had been mixed with Python's process-randomized string hash. The generator now uses the seed directly. Regression tests compare two interpreter hash seeds. Both 2M files encode identical text.
- Earlier summaries used the final round for split counts and replicated two shared fault checks across corpora. Schema 2 aggregates all measured rounds and reports rollback separately. A test injects errors before a perfect last round.
- The old manifest sampled RSS before report serialization and final verification. The worker now samples the process high-water mark after import. The 10K result includes the later stages, so historical RSS is not a like-for-like baseline.
- [Raw checkpoint](benchmarks/2026-12-20-v2.json) and [reproduction instructions](benchmark-methodology.md) cover five warmups, 23 measured imports, two fault checks and independent reconstruction of the synthetic inputs.

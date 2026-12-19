# `aj-novel-importer`

**Long-form Text ETL & Project Initialization Engine** — A local-first, zero-LLM, MIT-licensed Python engine that transforms large, inconsistently encoded raw text files and auxiliary materials into traceable, verifiable, and incrementally manageable project datasets.

Long-form Chinese novels (500K–2M+ characters) are the first landing scenario; the architecture generalizes naturally to knowledge-base preprocessing, RAG corpus cleaning, and long-term agent memory initialization.

---

## Key Engineering Highlights

- **Strict Layer Decoupling (Zero Third-Party Deps in Core)**: `core/` and `analysis/` are 100% pure Python 3.11+ standard library (enforced by AST boundary tests). Pydantic v2 validates only chapter/manifest boundaries in `contracts/`; `typer-slim` is confined to `cli.py`.
- **Two-Pass Binary Streaming (`64 KiB` Chunks)**: Tracks exact physical `[byte_start, byte_end)` offsets with C-accelerated `bytearray.find()` scanning, strict end-to-end decoding (zero silent byte replacement), and `O(single chapter)` rolling export memory.
- **Multi-Encoding Confidence Gate**: BOM probe + head/mid/tail `3 × 64 KiB` sampling scoring strict decode survival, `U+FFFD` replacement ratio, and GB2312 Level-1 common CJK plausibility—blocking ambiguous inputs (Exit Code `3`) instead of silently creating Mojibake.
- **Five-Layer Chapter Recognition State Machine**: Guards against dialogue pseudo-headings (`"第一章讲的是……"`) and leading bare TOC clusters while distinguishing true micro-chapters (`TOC_MAX_GAP_NON_WS_CHARS = 4`). Low-confidence candidates are **never silently dropped**.
- **Segment Ownership Ledger & 4-Layer Provenance**: Proves **zero silent text loss** via contiguous byte-gap auditing (`unassigned_gap_bytes == 0`) + exact non-whitespace visible-character stream SHA-256 conservation. Tracks `source_sha256`, `raw_slice_sha256`, `chapter_sha256`, and `normalized_sha256` (Unicode `NFC` + LF + trailing whitespace trim).
- **Atomic Safe Writes & Windows Lock Recovery**: Same-volume `Stage -> Verify (disk readback SHA-256) -> Backup -> Commit` with `.aj_recovery_*.json` crash journals, bounded retry backoff for transient Windows `PermissionError`, and compensating backup rollback.
- **4-Tier Multi-Feature Incremental Diff**: Prevents renumbering avalanches after mid-book insertions via Tier 1A full hash, Tier 1B **renumber-invariant body+title hash**, Tier 2/3 anchor + 3-gram Jaccard (`fuzzy_pool_prefilter_threshold = 200` guard), and Tier 4 reciprocal Top-1 `ambiguous` isolation.

---

## Three-Branch Data Governance (Separation of Powers)

| Layer | Directory | Access | Meaning |
| :--- | :--- | :--- | :--- |
| **Immutable Evidence** | `正文/` | Read-only (audited by `check`) | Occurred narrative facts (`.md` in `aj-novel`, `.txt` in `generic`, verbatim raw text) |
| **Author Intent** | `project_materials/` | Read-only copies + SHA-256 dedup | Author outlines, worldbuilding, character sheets (heuristics never promoted as facts) |
| **Derived Workspace** | `待确认/`, `审读/` *(optional `aj-novel` profile)* | Mutable by downstream tools | Pending AI/human drafts and audit notes—never allowed to mutate evidence |

---

## Quick Start

```bash
pip install -e ".[dev]"

# 1. Read-only preview (encoding, split counts, low-confidence candidates, batches)
aj-novel-import preview --source examples/sample-novel/sample_novel.txt

# 2. Initialize an aj-novel project (verbatim .md chapters + Clean-Room MIT placeholders)
aj-novel-import import \
  --source examples/sample-novel/sample_novel.txt \
  --output ./my_project \
  --materials examples/sample-outline/outline.md \
  --materials examples/sample-outline/worldbuilding.yaml \
  --material-type outline.md=outline \
  --material-type worldbuilding.yaml=worldbuilding \
  --outline-status complete

# 3. Initialize a generic ETL project (core evidence layer only, .txt chapters)
aj-novel-import import --source examples/sample-novel/sample_novel.txt --output ./etl_out --profile generic

# 4. Offline anti-tampering & crash-journal integrity audit
aj-novel-import check ./my_project
```

Full flags and exit codes (`0/1/2/3/4/5/6/10`): see [docs/cli-reference.md](docs/cli-reference.md).

---

## Real Benchmark Summary (`v1.0.0`)

Measured via isolated cold-start subprocesses (`python -m tests.performance.benchmark_suite`, `SEED = 20260101`, Windows NTFS, 12 logical CPUs, 15.9 GB RAM, Python 3.11.7). Full breakdown and uninstrumented note in [engineering/benchmark-results.md](engineering/benchmark-results.md).

| Corpus | Size | Chapters | Encoding (Conf.) | Layout | `N` | Mean / P95 Time (`tracemalloc` on) | Peak RSS | `tracemalloc` Peak | False / Missed Split | Conservation / Rollback |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Corpus-500K (UTF-8)` | 1.49 MB | 167 | `utf-8` (0.9843) | `volume_partitioned` | 5 | 4.579 s / 4.655 s | 36.05 MB | 2.115 MB | **0.0% / 0.0%** | **100% / 100%** |
| `Corpus-1M (UTF-8)` | 2.97 MB | 334 | `utf-8` (0.9845) | `volume_partitioned` | 5 | 9.087 s / 9.632 s | 37.46 MB | 4.194 MB | **0.0% / 0.0%** | **100% / 100%** |
| `Corpus-2M (UTF-8)` | 5.95 MB | 667 | `utf-8` (0.9855) | `volume_partitioned` | 5 | 22.436 s / 25.597 s | 40.58 MB | 9.064 MB | **0.0% / 0.0%** | **100% / 100%** |
| `Corpus-2M (GB18030)` | 3.97 MB | 667 | `gb18030` (0.9804) | `volume_partitioned` | 5 | 20.629 s / 24.277 s | 40.47 MB | 9.063 MB | **0.0% / 0.0%** | **100% / 100%** |
| `Corpus-Stress-10K` | 6.44 MB | 10,000 | `utf-8` (0.9848) | `bucket_partitioned` | 3 | 107.602 s / 110.451 s | 116.65 MB | 119.351 MB | **0.0% / 0.0%** | **100% / 100%** |

> *Uninstrumented 500K spot-check (without `tracemalloc` allocation hooks): **`1.807 s`**.*

---

## Documentation & Engineering Records

- **Architecture & Contracts**:
  - [docs/architecture.md](docs/architecture.md) · [docs/data-contracts.md](docs/data-contracts.md) · [docs/cli-reference.md](docs/cli-reference.md)
  - ADRs: [ADR-0001](docs/design-decisions/ADR-0001-two-pass-binary-streaming.md) · [ADR-0002](docs/design-decisions/ADR-0002-filesystem-and-manifest-over-db.md) · [ADR-0003](docs/design-decisions/ADR-0003-multi-feature-incremental-matching.md) · [ADR-0004](docs/design-decisions/ADR-0004-clean-room-mit-and-adapter-isolation.md)
- **Engineering Verification Archive**:
  - [engineering/problem-discovery.md](engineering/problem-discovery.md) *(10 documented engineering cases linked to live tests)*
  - [engineering/engineering-log.md](engineering/engineering-log.md) · [engineering/trade-offs.md](engineering/trade-offs.md) · [engineering/known-limitations.md](engineering/known-limitations.md)
  - [engineering/benchmark-methodology.md](engineering/benchmark-methodology.md) · [engineering/benchmark-results.md](engineering/benchmark-results.md)
- **Runnable Examples**:
  - [examples/sample-novel/](examples/sample-novel/) · [examples/sample-outline/](examples/sample-outline/) · [examples/sample-manifest/](examples/sample-manifest/) *(generated directly by `aj-novel-import`)*

---

## Clean-Room Decoupling & License

`aj-novel-importer` is built 100% from scratch under the **[MIT License](LICENSE)**. It contains **no LLM calls, no database lock-in, and zero third-party prompt/template files**. Downstream novel workflows (such as `aj-novel-skill`) remain physically separate; users may optionally mount local templates at runtime via `--template-dir`.

See [CHANGELOG.md](CHANGELOG.md) for release notes.

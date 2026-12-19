# Benchmark Methodology

This document defines the reproducible measurement protocol implemented in `tests/performance/benchmark_suite.py`.

## 1. Deterministic Synthetic Corpora (`SEED = 20260101`)

All corpora are generated programmatically in a temporary directory with exact `ground_truth.json` boundary annotations:

| Corpus | Target CJK Chars | Chapters | Volumes | Encoding | Injected Noise | Expected Layout | Warmup / Runs |
| :--- | :---: | :---: | :---: | :---: | :--- | :--- | :---: |
| `Corpus-500K (UTF-8)` | 500,000 | 167 | 2 | `UTF-8` | Dialogue pseudo-heading every 5th ch; fullwidth irregular heading every 10th ch | `volume_partitioned` | `1` / `5` |
| `Corpus-1M (UTF-8)` | 1,000,000 | 334 | 4 | `UTF-8` | Same as above + per-volume numbering reset | `volume_partitioned` | `1` / `5` |
| `Corpus-2M (UTF-8)` | 2,000,000 | 667 | 8 | `UTF-8` | Same as above + **200-line leading TOC cluster** | `volume_partitioned` | `1` / `5` |
| `Corpus-2M (GB18030)` | 2,000,000 | 667 | 8 | `GB18030` | Same as above + **200-line leading TOC cluster** | `volume_partitioned` | `1` / `5` |
| `Corpus-Stress-10K` | 2,000,000 | 10,000 | 0 | `UTF-8` | Dialogue pseudo-headings + fullwidth irregular headings | `bucket_partitioned` | `1` / `3` |

> `Corpus-Stress-10K` runs `3` measured iterations (instead of `5`) due to Windows NTFS real-time file creation overhead across 10,000+ small files per iteration. Every run writes to a brand-new temporary directory.

## 2. Cold-Start Execution & Telemetry Collection
- Each measured iteration spawns an **isolated Python subprocess** running `import_project()` end-to-end (`encoding="auto"`, `profile="aj-novel"`, full Stage -> Verify readback -> Backup -> Commit).
- **Timing**: `time.perf_counter()` around `import_project()`. Reports Mean, P50, P95, and StdDev across measured runs (warmup run discarded).
- **Memory**:
  - `peak_rss_mb`: OS-level process peak working set via Win32 `GetProcessMemoryInfo` (or POSIX `resource.getrusage`).
  - `peak_tracemalloc_mb`: Python heap peak captured via stdlib `tracemalloc.get_traced_memory()`.
- **Accuracy Metrics**:
  - `False Split Rate`: `false_splits / (injected_dialogue_lines + toc_entries)` × 100%.
  - `Missed Split Rate`: `missed_splits / expected_chapter_count` × 100%.
  - `Conservation Pass Rate`: fraction of runs passing both zero-gap byte coverage and exact non-whitespace SHA-256 equality (gate: `100%`).
- **Rollback Recovery Rate**: Dedicated fault-injection check simulating mid-staging `OSError` and post-backup commit `PermissionError`, asserting zero leftover staging/backup artifacts and exact preservation of original file hashes (gate: `100%`).

## 3. How to Reproduce Locally

```bash
python -m tests.performance.benchmark_suite --out-json bench_results.json
```

To run only the fast CI smoke gate:

```bash
pytest tests/performance/test_smoke_500k.py -v
```

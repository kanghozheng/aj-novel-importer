# Benchmark Methodology

This document defines the reproducible measurement protocol implemented in `tests/performance/benchmark_suite.py`.

Protocol version 2. The original benchmark used a process-dependent string hash and retained only aggregate results. Do not compare those timings as paired measurements.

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

Each corpus starts a fresh `random.Random(20260101)`. Corpus names, Python hash randomization and execution order do not affect the generator. LF endings are explicit. The two 2M encodings share identical Unicode content, including dialogue and TOC entries. The JSON records hashes of the encoded bytes and the UTF-8 representation, generator parameters, chapter line numbers and injected dialogue locations. Actual CJK totals include headings and noise. Repeated measurements use the same input.

## 2. Timing and memory

- Each warmup and measured round uses a fresh interpreter and an empty output location. The clock starts before constructing the import configuration and stops when `import_project` returns. It covers automatic encoding, chapter processing, staging, verification and publication. It excludes corpus generation, interpreter startup, module imports, scoring and cleanup. The operating system file cache is not flushed.
- `elapsed_ns` is measured with `perf_counter_ns`. Compute the arithmetic mean, sample standard deviation (n−1) and linear quantiles using sorted index `(n−1) × p`. With only 3 or 5 observations, P95 describes this sample and is unsuitable as a service-level guarantee.
- Tracing is on for all timed calls. `peak_tracemalloc_bytes` counts traced allocations during the call. RSS is the worker's lifetime peak working set sampled immediately after the import (Windows GetProcessMemoryInfo or POSIX getrusage). JSON keys ending in `_mb` use MiB (2²⁰ bytes). Missing RSS is null and excluded from maxima. The two peak values measure different things and must not be added.
- All raw rounds, including warmups, are checkpointed. Only `phase=measured` enters the summary. Warmups still have to pass quality checks. Outputs are new directories, so replacement and rollback are tested separately.

## 3. Quality measures

Compare sets of one-based start lines of formal chapters, excluding front matter, against the generator's ground truth. For each measured round, FP is the number of unexpected lines and FN the number of missing lines. The JSON stores both line lists. Pool counts before division.

| Measure | Definition |
| --- | --- |
| False discovery (%) | 100 × ΣFP / Σpredicted boundaries. Undefined if there are no predictions. |
| Missed split (%) | 100 × ΣFN / Σexpected boundaries. |
| Conservation | Count of rounds reporting full byte coverage, zero unassigned bytes and matching visible content, over measured rounds. |
| Rollback | Two suite-level checks, once each. An OSError during staging and a PermissionError during commit must preserve the original file hash and leave no transaction artifacts. |

Injected dialogue and TOC entries are a subset of non-boundaries. They are not the denominator for false discoveries. These results describe the generated texts only. Repeating the same corpus does not add linguistic diversity. The two rollback checks do not simulate power loss.

## 4. Reproduce and verify

Use the repository root and a dedicated Python 3.11 environment. For the recorded runtime package versions, see `benchmarks/requirements-runtime.txt`. Install the local checkout so workers import the exact code being evaluated.

```bash
python -m pip install -c engineering/benchmarks/requirements-runtime.txt -e ".[dev]"
python -m tests.performance.benchmark_suite --out-json my-run.json
python -m tests.performance.verify_benchmark my-run.json --check-code
python -m tests.performance.verify_benchmark engineering/benchmarks/2026-12-20-v2.json
```

Use a fresh output filename. A pre-existing path is rejected. An interrupted run keeps the last completed checkpoint without a completion timestamp. For a shorter run, add `--only 500K` to the benchmark command. The verifier requires all five groups. The CI smoke test runs separately with `python -m pytest tests/performance/test_smoke_500k.py` and checks accuracy, conservation and a traced memory ceiling.

The verifier regenerates the input bytes and ground truth, checks counts, phase order, quality gates and derived summaries. It does not remeasure recorded wall times. Optional `--check-code` compares the runner and the Python files under `src/` byte for byte via digests. Line-ending conversion can change the code fingerprint. For a timing comparison, keep Python, hardware, filesystem and background load as similar as possible.

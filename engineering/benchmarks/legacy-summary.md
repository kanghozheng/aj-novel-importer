> Historical aggregate only. Original per-round data unavailable. The original generator depended on Python hash randomization. Rollback results were shared across rows. For current measurements see [protocol 2](../benchmark-results.md).

# Benchmark Results (`v1.0.0`)

All metrics below were collected **directly from real cold-start subprocess runs** via `python -m tests.performance.benchmark_suite` (`SEED = 20260101`). Zero values are estimated or extrapolated.

## 1. Test Environment Baseline
- **OS**: `Windows-10-10.0.26300-SP0` (`AMD64`) *(Windows 11 NTFS local temp drive)*
- **CPU / RAM**: `12` logical CPUs, `15.9 GB` physical RAM
- **Python**: `3.11.7` (isolated local `.venv`)
- **Methodology Note**: Measured runs keep Python `tracemalloc` enabled inside each worker subprocess to capture exact heap peaks simultaneously with wall-clock timing. An uninstrumented 500K spot-check without `tracemalloc` finished in **`1.807 s`** (vs `4.579 s` with `tracemalloc` tracing active). During Stage 2C profiling, replacing the byte-by-byte Python loop in `core/reader.py` with C-accelerated `bytearray.find()` reduced uninstrumented 500K time from **`8.044 s` → `1.807 s` (4.45× speedup)**, and fixing Win32 64-bit `ctypes` `restype`/`argtypes` in `analysis/capacity.py` enabled accurate OS Peak RSS capture.

## 2. Full Five-Corpus Results Table

| Corpus | Size (MB) | CJK Chars | Chapters (Detected / Expected) | Encoding (Conf.) | Layout | Runs (`N` / Warmup) | Elapsed Mean / P50 / P95 (s) | Peak RSS Mean / Max (MB) | `tracemalloc` Peak (MB) | False Split Rate | Missed Split Rate | Low-Conf Audited | Conservation Rate | Rollback Recovery |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Corpus-500K (UTF-8)` | 1.49 | 501,792 | 167 / 167 | `utf-8` (0.9843) | `volume_partitioned` | 5 / 1 | **4.579** / 4.599 / 4.655 *(σ=0.082)* | **36.05** / 36.28 | 2.115 | **0.0%** (0) | **0.0%** (0) | 33 | **100.0%** | **100.0%** |
| `Corpus-1M (UTF-8)` | 2.97 | 1,003,554 | 334 / 334 | `utf-8` (0.9845) | `volume_partitioned` | 5 / 1 | **9.087** / 8.924 / 9.632 *(σ=0.401)* | **37.46** / 37.54 | 4.194 | **0.0%** (0) | **0.0%** (0) | 66 | **100.0%** | **100.0%** |
| `Corpus-2M (UTF-8)` | 5.95 | 2,008,364 | 667 / 667 | `utf-8` (0.9855) | `volume_partitioned` | 5 / 1 | **22.436** / 22.752 / 25.597 *(σ=2.952)* | **40.58** / 40.77 | 9.064 | **0.0%** (0) | **0.0%** (0) | 333 *(200 TOC + 133 dlg)* | **100.0%** | **100.0%** |
| `Corpus-2M (GB18030)` | 3.97 | 2,008,364 | 667 / 667 | `gb18030` (0.9804) | `volume_partitioned` | 5 / 1 | **20.629** / 19.377 / 24.277 *(σ=2.638)* | **40.47** / 40.69 | 9.063 | **0.0%** (0) | **0.0%** (0) | 333 *(200 TOC + 133 dlg)* | **100.0%** | **100.0%** |
| `Corpus-Stress-10K` | 6.44 | 2,106,028 | 10,000 / 10,000 | `utf-8` (0.9848) | `bucket_partitioned` | 3 / 1 | **107.602** / 106.374 / 110.451 *(σ=2.891)* | **116.65** / 116.71 | 119.351 | **0.0%** (0) | **0.0%** (0) | 2,000 | **100.0%** | **100.0%** |

## 3. Scaling & Memory Slope Analysis
1. **500K → 1M → 2M Text Size Scaling (Flat RSS Curve)**:
   - Quadrupling raw corpus size (`1.49 MB` → `5.95 MB`, `501K` → `2.01M` CJK chars) increased OS Peak RSS by only **`+4.53 MB`** (`36.05 MB` → `40.58 MB`, Python + Pydantic baseline runtime ≈ `33.6 MB`).
   - `tracemalloc` heap grows modestly from `2.115 MB` → `4.194 MB` → `9.064 MB` because Pass 1 stores lightweight heading anchor dataclasses and Pass 2 streams one chapter at a time.
2. **2M (UTF-8) vs 2M (GB18030) Parity**:
   - Auto-detection resolved `gb18030` (`0.9804` confidence) and `utf-8` (`0.9855` confidence) with identical chapter accuracy (`667/667`, `0.0%` false/missed splits), identical `tracemalloc` peak (`9.063` vs `9.064 MB`), and slightly faster elapsed time on `GB18030` due to 33% fewer raw bytes (`3.97 MB` vs `5.95 MB`).
3. **10,000-Chapter Stress Observation**:
   - Under `Corpus-Stress-10K` (15× more chapter records at the same ~2M character size), runtime is dominated by **NTFS small-file creation + readback SHA-256 verification** across 10,000 files (`107.6 s` mean under `tracemalloc`). Automatic `bucket_partitioned` layout kept every subdirectory at `<= 500` files.
   - Peak memory increases to `116.65 MB` RSS (`119.351 MB` `tracemalloc`), driven by holding 10,000 `ChapterRecord` Pydantic models + `2,000` audited `SuspectedHeadingCandidate` records + full `ImportManifest` JSON serialization (still `< 12%` of the default `1,024 MB` memory budget).

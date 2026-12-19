# Long-form import benchmark · protocol 2

[Raw JSON](benchmarks/2026-12-20-v2.json) · [Method and reproduction](benchmark-methodology.md) · [Runtime versions](benchmarks/requirements-runtime.txt)

Run window (UTC) from 2026-12-19T16:34:15.442957+00:00 to 2026-12-19T16:48:36.175640+00:00. System reported `Windows-10-10.0.26300-SP0`, AMD64, 12 logical CPUs, 15.9 GiB RAM and Python 3.11.7. The run used the local 1.0.0 source tree with input protection. Exact source and runner fingerprints are in the JSON.

## Time and memory

Five warmups are retained in the data and excluded below. Each of the 23 measured imports used a fresh process and output directory with allocation tracing enabled. P95 is an interpolated sample statistic. With only 3–5 observations, it should not be used for latency guarantees.

| Corpus | CJK chars | Input MiB | N | Mean (s) | P50 (s) | P95 (s) | SD (s) | Max RSS (MiB) | Max traced (MiB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 500K (UTF-8) | 501,792 | 1.49 | 5 | 4.673 | 4.658 | 4.786 | 0.084 | 39.45 | 2.115 |
| 1M (UTF-8) | 1,003,554 | 2.97 | 5 | 8.955 | 8.998 | 9.037 | 0.096 | 43.38 | 4.190 |
| 2M (UTF-8) | 2,008,364 | 5.95 | 5 | 18.775 | 18.444 | 20.137 | 1.264 | 53.52 | 9.064 |
| 2M (GB18030) | 2,008,364 | 3.97 | 5 | 20.240 | 20.244 | 20.582 | 0.265 | 53.89 | 9.064 |
| Stress-10K | 2,106,028 | 6.44 | 3 | 120.782 | 120.407 | 124.621 | 4.132 | 252.54 | 119.351 |

## Boundary and content checks

| Corpus | Formal chapters per run | Predicted / expected across runs | FP | FN | Low-confidence candidates per run | Conservation |
|---|---:|---:|---:|---:|---:|---:|
| 500K (UTF-8) | 167 | 835 / 835 | 0 | 0 | 33 | 5/5 |
| 1M (UTF-8) | 334 | 1,670 / 1,670 | 0 | 0 | 66 | 5/5 |
| 2M (UTF-8) | 667 | 3,335 / 3,335 | 0 | 0 | 333 | 5/5 |
| 2M (GB18030) | 667 | 3,335 / 3,335 | 0 | 0 | 333 | 5/5 |
| Stress-10K | 10,000 | 30,000 / 30,000 | 0 | 0 | 2,000 | 3/3 |

False discoveries and misses were both 0% on these synthetic samples. The two 2M encodings use the same Unicode text. Repeated imports test consistency, not accuracy on previously unseen manuscripts. The 10K workload changes chapter size, layout and file count simultaneously, so this run does not isolate the cost of any one factor.

## Independent fault injection

Both checks passed once for the suite. The staging OSError and the commit PermissionError each left the original file hash intact and no transaction debris. No per-corpus rollback percentage is inferred.

## Audit

The JSON includes nanosecond timings, traced bytes, process memory readings, expected start lines, split differences and corpus hashes. Verify from the repository root with:

```bash
python -m tests.performance.verify_benchmark engineering/benchmarks/2026-12-20-v2.json
```

Raw file SHA-256 (original bytes): `c685137852092de076453d5794a58772c0f74ed37140c8d0b76886ee39633998`.

The old summary is retained [for historical context](benchmarks/legacy-summary.md). Different seed derivation and RSS sampling points preclude direct speedup claims.

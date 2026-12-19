# Known Limitations & Mitigations

Disclosed openly as part of `aj-novel-importer` 1.0 engineering transparency.

1. **Information-Theoretic Undecidability of Encoding Detection on Short / Rare Texts**
   - *Limitation*: Very short BOM-less files (< 64 bytes), manuscripts composed heavily of rare CJK Extension B–I characters outside GB2312 Level-1, or files concatenating mixed UTF-8 + GBK segments cannot always be uniquely classified automatically.
   - *Mitigation*: Ambiguous or low-confidence detections block explicitly with Exit Code `3` and display candidate scores; users pass `--encoding` explicitly, and full-stream `strict` decoding still pinpoints exact mixed-encoding byte offsets.

2. **Rule-Based Limits on Purely Literary / Marker-Free Headings**
   - *Limitation*: Being strictly zero-LLM, the default five-layer splitter cannot infer purely poetic standalone headings lacking chapter/volume markers (e.g., a bare line reading `"春雪"` or `"残阳"`), and overly broad custom regexes may overlap with standalone poems.
   - *Mitigation*: Every unaccepted heading candidate is retained in `low_confidence_candidates`, paired with zero-write `preview`, custom `--rules`, and dual-anchored `--corrections` overrides.

3. **Ambiguity in Heavy Rewrites, `1:N` Splits, and `N:1` Merges**
   - *Limitation*: When a chapter is simultaneously rewritten (>65% content changed) and retitled, or split/merged across multiple chapters, deterministic text features cannot guarantee a unique mapping.
   - *Mitigation*: Reciprocal contention detection isolates these cases as `ambiguous` with ranked candidate scores rather than silently corrupting downstream chapter references.

4. **Windows NTFS + Real-Time Antivirus Overhead on 10,000+ Small Files**
   - *Limitation*: Exporting 10,000+ individual chapter files on Windows NTFS triggers per-file real-time scan hooks (e.g., Defender) and directory metadata contention, making wall-clock export time markedly slower than Linux `ext4`/`tmpfs`.
   - *Mitigation*: Automatically transitions volume-less projects exceeding `1,000` chapters to `bucket_partitioned` subdirectories (500 files per bucket). Benchmarks record exact OS, run counts, and file layout context.

5. **Non-ACID Directory Swap & External File Handle Locks on Windows**
   - *Limitation*: OS filesystems do not provide a single hardware-atomic instruction to swap two non-empty directories (`ReplaceFileW` applies to single files). A millisecond window exists between `target -> backup` and `staging -> target`, and editors/Explorer previews holding open handles trigger `PermissionError`.
   - *Mitigation*: Same-volume staging, bounded backoff retries (`100ms -> 300ms -> 900ms`), automatic compensating rollback, and `.aj_recovery_*.json` crash journals diagnosed by `aj-novel-import check`.

6. **Raw Character Batches vs Heterogeneous LLM Token Limits**
   - *Limitation*: `--target-batch-chars 30000` operates on deterministic Unicode character counts. Actual token counts vary across model tokenizers and exclude downstream system prompts and historical cards.
   - *Mitigation*: Both `raw_char_count` and `cjk_char_count` are emitted per chapter and per batch without duplicating body text, allowing downstream skills to regroup chapters precisely to their model's window.

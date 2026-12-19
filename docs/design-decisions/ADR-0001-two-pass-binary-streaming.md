# ADR-0001: Two-Pass Binary Streaming Over Full In-Memory Loading

- **Status**: Accepted
- **Date**: 2026-12-19

## Context
`aj-novel-importer` targets long-form Chinese novels spanning 500K–2M+ characters (and source files up to 200 MB). Naive `Path.read_text()` + `re.split()` pipelines hold multiple full-text copies in memory simultaneously (source string, split chunks, normalized copies, Pydantic model trees), causing 8–15× memory amplification. Furthermore, Python's `TextIOWrapper.tell()` cannot provide fast, accurate raw physical byte offsets across universal newline conversions.

However, a naive single-pass "split and write immediately" loop cannot inspect global chapter-length distributions (IQR/median) or demote leading Table-of-Contents (TOC) clusters retroactively without rewriting output files.

## Decision
Implement a **Two-Pass Binary Streaming Pipeline**:
1. `BinaryLineStreamReader` reads raw `64 KiB` binary chunks, splits lines at exact byte boundaries (holding trailing `\r` across chunk edges for split `\r\n`), and tracks exact `[byte_start, byte_end)` offsets alongside strict incremental decoding.
2. **Pass 1** computes `source_sha256`, `source_non_ws_sha256`, and line-ending stats while running the five-layer splitter. Only lightweight heading anchor records are retained in RAM (`O(num_chapters)`).
3. **Pass 2** seeks each locked `[byte_start, byte_end)` slice sequentially, keeping only **one chapter** in memory at a time while computing L2/L3/L4 hashes and writing directly to the staging directory.

## Rejected Alternatives
- **Full in-memory loading**: Unacceptable peak memory scaling on large files and high GC churn.
- **Single-pass eager export**: Unable to detect leading TOC clusters or run global median length sanity checks before writing files.

## Consequences
- Memory footprint scales with single-chapter size + anchor count rather than whole-book size.
- Adds one sequential OS-cached read pass (negligible latency on modern SSDs compared to NTFS file creation overhead).
- Core streaming and splitting modules remain 100% pure Python standard library with zero Pydantic dependencies.

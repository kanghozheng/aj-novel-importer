# ADR-0003: Multi-Feature Incremental Matching With Ambiguity Isolation

- **Status**: Accepted
- **Date**: 2026-12-19

## Context
Long-form serialized fiction frequently undergoes mid-book chapter insertions (shifting all subsequent chapter numbers by `+1` or more), light prose polishing, title renames, deletions, and chapter splits/merges.

Naive matching strategies fail sharply:
- **Matching by `seq_index` or `raw_chapter_no`**: Inserting 1 chapter at Ch 50 causes an avalanche marking Ch 51–600 as changed.
- **Matching solely by full-text SHA-256**: Fixing a single typo breaks chapter continuity entirely.

## Decision
Implement a **four-tier multi-feature matching funnel** with permanent `chapter_id` decoupling and explicit `ambiguous` isolation:
1. **Tier 1A**: Exact `normalized_sha256` match (`unchanged` if same slot and title, else `moved_or_renumbered`).
2. **Tier 1B**: Renumber-invariant exact hash over `clean_title` + body (excluding changed chapter-number heading line), catching shifted headings after mid-book insertions with zero fuzzy cost.
3. **Tier 2 & Tier 3**: Title/head/tail anchor + character 3-gram Jaccard similarity (`>= 0.60` with anchor hit, `>= 0.80` body-only). When the unmatched pool exceeds `fuzzy_pool_prefilter_threshold` (default `200`), prefilter by normalized title, head/tail 48-char buckets, and nearby sequence window to prevent $O(N^2)$ degradation.
4. **Tier 4**: Reciprocal Top-1 contention detection flags `1:N` splits, `N:1` merges, gray-zone scores (`[0.35, 0.60)`), and low-margin ties (`< 0.10`) as `ambiguous` for human review.

## Rejected Alternatives
- **Position/number-based diffing**: Breaks under any mid-book insertion or deletion.
- **Force-assigning best match regardless of contention**: Risks corrupting downstream notes bound to split/merged chapters.

## Consequences
- Mid-book insertions across 200+ chapters accurately classify shifted chapters as `moved_or_renumbered` while isolating splits as `ambiguous`.
- Verified in `tests/integration/test_incremental.py` (including 209-chapter prefilter activation test).

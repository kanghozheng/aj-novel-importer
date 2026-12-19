"""Four-tier multi-feature incremental diff engine with O(N^2) prefilter guard."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from aj_novel_importer.adapters.base import resolve_safe_relative_path
from aj_novel_importer.analysis.fingerprint import compute_normalized_sha256
from aj_novel_importer.contracts import (
    CandidateMatchScore,
    ChapterDiffEntry,
    DiffStatusKind,
    ImportManifest,
    IncrementalDiffReport,
    MaterialDiffEntry,
    MaterialRecord,
)
from aj_novel_importer.core.normalizer import extract_non_whitespace_chars
from aj_novel_importer.exceptions import UsageOrConfigError

ANCHOR_CHAR_LEN: Final[int] = 200
PREFILTER_KEY_LEN: Final[int] = 48
AMBIGUOUS_JACCARD_FLOOR: Final[float] = 0.35
SPLIT_MERGE_CONTAINMENT_THRESHOLD: Final[float] = 0.62
TIER2_TITLE_JACCARD_THRESHOLD: Final[float] = 0.60
TIER3_BODY_JACCARD_THRESHOLD: Final[float] = 0.80

_TITLE_CLEAN_RE: Final[re.Pattern[str]] = re.compile(r"[\s\W_]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class ChapterContentSnapshot:
    """In-memory descriptor of a chapter for multi-feature incremental comparison."""

    chapter_id: str
    seq_index: int
    raw_title: str
    clean_title: str
    normalized_sha256: str
    text: str


@dataclass(frozen=True, slots=True)
class _ExtractedFeatures:
    norm_title: str
    head_anchor: str
    tail_anchor: str
    head_bucket_key: str
    tail_bucket_key: str
    ngrams: frozenset[str]


def _build_char_3grams(visible_text: str) -> frozenset[str]:
    if not visible_text:
        return frozenset()
    if len(visible_text) < 3:
        return frozenset({visible_text})
    return frozenset(visible_text[i : i + 3] for i in range(len(visible_text) - 2))


def _compute_renumber_invariant_hash(snap: ChapterContentSnapshot) -> str:
    """Hash ``clean_title`` + body (excluding first heading line) to catch pure renumbering."""
    norm_title = _TITLE_CLEAN_RE.sub("", snap.clean_title).lower()
    lines = snap.text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    first_non_empty_idx: int | None = None
    for idx, ln in enumerate(lines):
        if ln.strip():
            first_non_empty_idx = idx
            break
    if first_non_empty_idx is not None and len(lines) > first_non_empty_idx + 1:
        first_stripped = lines[first_non_empty_idx].strip()
        if first_stripped == snap.raw_title.strip() or snap.clean_title in first_stripped:
            body_part = "\n".join(lines[first_non_empty_idx + 1 :])
        else:
            body_part = snap.text
    else:
        body_part = snap.text
    return compute_normalized_sha256(f"{norm_title}\n{body_part}")


def _extract_features(snap: ChapterContentSnapshot) -> _ExtractedFeatures:
    norm_title = _TITLE_CLEAN_RE.sub("", snap.clean_title).lower()
    visible = extract_non_whitespace_chars(snap.text)
    head_anchor = visible[:ANCHOR_CHAR_LEN]
    tail_anchor = visible[-ANCHOR_CHAR_LEN:] if visible else ""
    return _ExtractedFeatures(
        norm_title=norm_title,
        head_anchor=head_anchor,
        tail_anchor=tail_anchor,
        head_bucket_key=head_anchor[:PREFILTER_KEY_LEN],
        tail_bucket_key=tail_anchor[-PREFILTER_KEY_LEN:] if tail_anchor else "",
        ngrams=_build_char_3grams(visible),
    )


def _jaccard_and_containment(
    ngrams_a: frozenset[str],
    ngrams_b: frozenset[str],
) -> tuple[float, float]:
    if not ngrams_a and not ngrams_b:
        return (1.0, 1.0)
    if not ngrams_a or not ngrams_b:
        return (0.0, 0.0)
    inter = len(ngrams_a & ngrams_b)
    if inter == 0:
        return (0.0, 0.0)
    union = len(ngrams_a) + len(ngrams_b) - inter
    min_len = min(len(ngrams_a), len(ngrams_b))
    return (round(inter / union, 4), round(inter / min_len, 4))


def load_snapshots_from_project(
    project_dir: Path,
    manifest: ImportManifest,
) -> tuple[ChapterContentSnapshot, ...]:
    """Load chapter text snapshots from an initialized on-disk project directory."""
    snapshots: list[ChapterContentSnapshot] = []
    for ch in manifest.chapters:
        ch_path = resolve_safe_relative_path(project_dir, ch.rel_path)
        text = ch_path.read_text(encoding="utf-8")
        snapshots.append(
            ChapterContentSnapshot(
                chapter_id=ch.chapter_id,
                seq_index=ch.seq_index,
                raw_title=ch.raw_title,
                clean_title=ch.clean_title,
                normalized_sha256=ch.normalized_sha256,
                text=text,
            )
        )
    return tuple(snapshots)


def _diff_materials_independently(
    old_materials: Sequence[MaterialRecord],
    new_materials: Sequence[MaterialRecord],
) -> list[MaterialDiffEntry]:
    active_old = {
        m.original_filename: m
        for m in old_materials
        if m.import_status in ("imported", "deduplicated_alias")
    }
    active_new = {
        m.original_filename: m
        for m in new_materials
        if m.import_status in ("imported", "deduplicated_alias")
    }

    diffs: list[MaterialDiffEntry] = []
    all_names = sorted(set(active_old) | set(active_new))
    for fname in all_names:
        o_mat = active_old.get(fname)
        n_mat = active_new.get(fname)
        if o_mat is not None and n_mat is not None:
            status: Literal["unchanged", "modified"] = (
                "unchanged" if o_mat.source_sha256 == n_mat.source_sha256 else "modified"
            )
            diffs.append(
                MaterialDiffEntry(
                    diff_status=status,
                    material_id=n_mat.material_id,
                    original_filename=fname,
                    old_sha256=o_mat.source_sha256,
                    new_sha256=n_mat.source_sha256,
                )
            )
        elif n_mat is not None:
            diffs.append(
                MaterialDiffEntry(
                    diff_status="added",
                    material_id=n_mat.material_id,
                    original_filename=fname,
                    old_sha256=None,
                    new_sha256=n_mat.source_sha256,
                )
            )
        elif o_mat is not None:
            diffs.append(
                MaterialDiffEntry(
                    diff_status="deleted",
                    material_id=o_mat.material_id,
                    original_filename=fname,
                    old_sha256=o_mat.source_sha256,
                    new_sha256=None,
                )
            )
    return diffs


def compute_incremental_diff(
    *,
    base_manifest: ImportManifest,
    old_chapters: Sequence[ChapterContentSnapshot],
    new_chapters: Sequence[ChapterContentSnapshot],
    new_materials: Sequence[MaterialRecord] = (),
    new_source_sha256: str | None = None,
    fuzzy_pool_prefilter_threshold: int = 200,
) -> IncrementalDiffReport:
    """Execute 4-tier incremental matching between historical and newly parsed chapters."""
    if fuzzy_pool_prefilter_threshold <= 0:
        raise UsageOrConfigError("fuzzy_pool_prefilter_threshold must be > 0.")

    entries: list[ChapterDiffEntry] = []
    matched_old_ids: set[str] = set()
    matched_new_ids: set[str] = set()

    # ── Tier 1A: Exact full normalized_sha256 matching ───────────────────────
    old_by_hash: dict[str, list[ChapterContentSnapshot]] = defaultdict(list)
    new_by_hash: dict[str, list[ChapterContentSnapshot]] = defaultdict(list)
    for o_ch in old_chapters:
        old_by_hash[o_ch.normalized_sha256].append(o_ch)
    for n_ch in new_chapters:
        new_by_hash[n_ch.normalized_sha256].append(n_ch)

    for digest, o_group in old_by_hash.items():
        n_group = new_by_hash.get(digest)
        if not n_group:
            continue
        if len(o_group) == len(n_group):
            for o_item, n_item in zip(o_group, n_group, strict=True):
                matched_old_ids.add(o_item.chapter_id)
                matched_new_ids.add(n_item.chapter_id)
                same_slot = (
                    o_item.seq_index == n_item.seq_index and o_item.raw_title == n_item.raw_title
                )
                status: DiffStatusKind = "unchanged" if same_slot else "moved_or_renumbered"
                entries.append(
                    ChapterDiffEntry(
                        diff_status=status,
                        old_chapter_id=o_item.chapter_id,
                        new_chapter_id=n_item.chapter_id,
                        old_seq_index=o_item.seq_index,
                        new_seq_index=n_item.seq_index,
                        match_tier="exact_hash",
                        similarity_score=1.0,
                    )
                )

    # ── Tier 1B: Renumber-invariant exact body + clean_title hash matching ───
    # Catches mid-book insertions where heading '第51章 风雪' shifts to '第53章 风雪'
    # while clean_title ('风雪') and the entire chapter body remain 100% identical.
    old_by_body_hash: dict[str, list[ChapterContentSnapshot]] = defaultdict(list)
    new_by_body_hash: dict[str, list[ChapterContentSnapshot]] = defaultdict(list)
    for o_ch in old_chapters:
        if o_ch.chapter_id not in matched_old_ids:
            old_by_body_hash[_compute_renumber_invariant_hash(o_ch)].append(o_ch)
    for n_ch in new_chapters:
        if n_ch.chapter_id not in matched_new_ids:
            new_by_body_hash[_compute_renumber_invariant_hash(n_ch)].append(n_ch)

    for b_digest, o_bgroup in old_by_body_hash.items():
        n_bgroup = new_by_body_hash.get(b_digest)
        if not n_bgroup:
            continue
        if len(o_bgroup) == len(n_bgroup):
            for o_item, n_item in zip(o_bgroup, n_bgroup, strict=True):
                matched_old_ids.add(o_item.chapter_id)
                matched_new_ids.add(n_item.chapter_id)
                entries.append(
                    ChapterDiffEntry(
                        diff_status="moved_or_renumbered",
                        old_chapter_id=o_item.chapter_id,
                        new_chapter_id=n_item.chapter_id,
                        old_seq_index=o_item.seq_index,
                        new_seq_index=n_item.seq_index,
                        match_tier="exact_hash",
                        similarity_score=1.0,
                    )
                )

    rem_old = [o for o in old_chapters if o.chapter_id not in matched_old_ids]
    rem_new = [n for n in new_chapters if n.chapter_id not in matched_new_ids]

    # ── O(N^2) Prefilter Guard (Review Revision #4) ──────────────────────────
    prefilter_applied = (
        len(rem_old) > fuzzy_pool_prefilter_threshold
        or len(rem_new) > fuzzy_pool_prefilter_threshold
    )

    if rem_old and rem_new:
        old_feats = {o.chapter_id: _extract_features(o) for o in rem_old}
        new_feats = {n.chapter_id: _extract_features(n) for n in rem_new}

        old_by_id = {o.chapter_id: o for o in rem_old}
        title_index: dict[str, set[str]] = defaultdict(set)
        head_index: dict[str, set[str]] = defaultdict(set)
        tail_index: dict[str, set[str]] = defaultdict(set)
        seq_index_map: dict[int, set[str]] = defaultdict(set)

        if prefilter_applied:
            for o in rem_old:
                of = old_feats[o.chapter_id]
                if of.norm_title:
                    title_index[of.norm_title].add(o.chapter_id)
                if of.head_bucket_key:
                    head_index[of.head_bucket_key].add(o.chapter_id)
                if of.tail_bucket_key:
                    tail_index[of.tail_bucket_key].add(o.chapter_id)
                seq_index_map[o.seq_index].add(o.chapter_id)

        # Evaluate candidate similarity edges above ambiguous/containment floor
        # pair_metrics[(old_id, new_id)] = (jaccard, containment, CandidateMatchScore)
        edges_by_new: dict[str, list[tuple[str, float, float, CandidateMatchScore]]] = defaultdict(
            list
        )
        edges_by_old: dict[str, list[tuple[str, float, float]]] = defaultdict(list)

        for n in rem_new:
            nf = new_feats[n.chapter_id]
            if prefilter_applied:
                cand_old_ids: set[str] = set()
                if nf.norm_title:
                    cand_old_ids |= title_index.get(nf.norm_title, set())
                if nf.head_bucket_key:
                    cand_old_ids |= head_index.get(nf.head_bucket_key, set())
                if nf.tail_bucket_key:
                    cand_old_ids |= tail_index.get(nf.tail_bucket_key, set())
                for seq_probe in range(max(0, n.seq_index - 6), n.seq_index + 7):
                    cand_old_ids |= seq_index_map.get(seq_probe, set())
                candidate_olds = [old_by_id[oid] for oid in sorted(cand_old_ids)]
            else:
                candidate_olds = rem_old

            for o in candidate_olds:
                of = old_feats[o.chapter_id]
                jacc, cont = _jaccard_and_containment(of.ngrams, nf.ngrams)
                title_hit = bool(of.norm_title and of.norm_title == nf.norm_title)
                head_hit = bool(
                    of.head_anchor and nf.head_anchor and of.head_anchor[:80] == nf.head_anchor[:80]
                )
                tail_hit = bool(
                    of.tail_anchor
                    and nf.tail_anchor
                    and of.tail_anchor[-80:] == nf.tail_anchor[-80:]
                )
                min_gram_size = min(len(of.ngrams), len(nf.ngrams))
                is_split_or_merge_link = (
                    min_gram_size >= 8 and cont >= SPLIT_MERGE_CONTAINMENT_THRESHOLD
                )
                if jacc >= AMBIGUOUS_JACCARD_FLOOR or is_split_or_merge_link:
                    effective_score = max(jacc, round(cont * 0.72, 4))
                    cand_model = CandidateMatchScore(
                        old_chapter_id=o.chapter_id,
                        similarity_score=jacc,
                        title_matched=title_hit,
                        head_anchor_matched=head_hit,
                        tail_anchor_matched=tail_hit,
                    )
                    edges_by_new[n.chapter_id].append(
                        (o.chapter_id, jacc, effective_score, cand_model)
                    )
                    edges_by_old[o.chapter_id].append((n.chapter_id, jacc, effective_score))

        # Sort edges per old/new chapter by (effective_score, jaccard) descending
        sorted_by_new: dict[str, list[tuple[str, float, float, CandidateMatchScore]]] = {
            nid: sorted(links, key=lambda item: (item[2], item[1]), reverse=True)
            for nid, links in edges_by_new.items()
        }
        sorted_by_old: dict[str, list[tuple[str, float, float]]] = {
            oid: sorted(links, key=lambda item: (item[2], item[1]), reverse=True)
            for oid, links in edges_by_old.items()
        }

        # Detect 1:N split contention (multiple new chapters claim the same top-1 old chapter)
        # and N:1 merge contention (multiple old chapters claim the same top-1 new chapter)
        new_claiming_top_old: dict[str, list[str]] = defaultdict(list)
        for nid, n_links in sorted_by_new.items():
            if n_links:
                new_claiming_top_old[n_links[0][0]].append(nid)

        old_claiming_top_new: dict[str, list[str]] = defaultdict(list)
        for oid, o_links in sorted_by_old.items():
            if o_links:
                old_claiming_top_new[o_links[0][0]].append(oid)

        ambiguous_old_ids: set[str] = {
            oid for oid, claimants in new_claiming_top_old.items() if len(claimants) >= 2
        }
        ambiguous_new_ids: set[str] = {
            nid for nid, claimants in old_claiming_top_new.items() if len(claimants) >= 2
        }
        for oid in list(ambiguous_old_ids):
            ambiguous_new_ids.update(new_claiming_top_old[oid])
        for nid in list(ambiguous_new_ids):
            ambiguous_old_ids.update(old_claiming_top_new[nid])

        for n in rem_new:
            n_links = sorted_by_new.get(n.chapter_id, [])
            if not n_links:
                continue

            sorted_cands = [item[3] for item in n_links]
            best_oid, best_jacc, best_eff, best_cand = n_links[0]

            # Check whether best_oid reciprocally ranks n as its top-1 new chapter
            old_top_nid = sorted_by_old[best_oid][0][0] if best_oid in sorted_by_old else None
            if old_top_nid != n.chapter_id and n.chapter_id not in ambiguous_new_ids:
                # Non-reciprocal weak match: only emit ambiguous if best_oid wasn't cleanly claimed
                if len(new_claiming_top_old.get(best_oid, [])) == 0:
                    matched_new_ids.add(n.chapter_id)
                    matched_old_ids.add(best_oid)
                    entries.append(
                        ChapterDiffEntry(
                            diff_status="ambiguous",
                            old_chapter_id=best_oid,
                            new_chapter_id=n.chapter_id,
                            old_seq_index=old_by_id[best_oid].seq_index,
                            new_seq_index=n.seq_index,
                            match_tier="ambiguous_conflict",
                            similarity_score=best_jacc,
                            candidate_matches=sorted_cands,
                        )
                    )
                continue

            best_old = old_by_id[best_oid]

            # Check runner-up margin when title does not uniquely disambiguate
            close_runner_up = False
            if len(n_links) >= 2:
                _, _, second_eff, second_cand = n_links[1]
                uniquely_titled = best_cand.title_matched and not second_cand.title_matched
                if not uniquely_titled and (best_eff - second_eff) < 0.10:
                    close_runner_up = True

            if (
                n.chapter_id in ambiguous_new_ids
                or best_oid in ambiguous_old_ids
                or close_runner_up
            ):
                matched_new_ids.add(n.chapter_id)
                matched_old_ids.add(best_oid)
                if n.chapter_id in ambiguous_new_ids:
                    matched_old_ids.update(old_claiming_top_new.get(n.chapter_id, []))
                entries.append(
                    ChapterDiffEntry(
                        diff_status="ambiguous",
                        old_chapter_id=best_oid,
                        new_chapter_id=n.chapter_id,
                        old_seq_index=best_old.seq_index,
                        new_seq_index=n.seq_index,
                        match_tier="ambiguous_conflict",
                        similarity_score=best_jacc,
                        candidate_matches=sorted_cands,
                    )
                )
                continue

            # Clean reciprocal 1:1 edge: classify into Tier 2, Tier 3, or Tier 4 gray-zone
            matched_new_ids.add(n.chapter_id)
            matched_old_ids.add(best_oid)

            has_anchor = (
                best_cand.title_matched
                or best_cand.head_anchor_matched
                or best_cand.tail_anchor_matched
            )
            is_tier2 = has_anchor and best_jacc >= TIER2_TITLE_JACCARD_THRESHOLD
            is_tier3 = best_jacc >= TIER3_BODY_JACCARD_THRESHOLD

            if is_tier2:
                entries.append(
                    ChapterDiffEntry(
                        diff_status="modified",
                        old_chapter_id=best_oid,
                        new_chapter_id=n.chapter_id,
                        old_seq_index=best_old.seq_index,
                        new_seq_index=n.seq_index,
                        match_tier="title_and_similarity",
                        similarity_score=best_jacc,
                        candidate_matches=sorted_cands,
                    )
                )
            elif is_tier3:
                entries.append(
                    ChapterDiffEntry(
                        diff_status="modified",
                        old_chapter_id=best_oid,
                        new_chapter_id=n.chapter_id,
                        old_seq_index=best_old.seq_index,
                        new_seq_index=n.seq_index,
                        match_tier="body_similarity",
                        similarity_score=best_jacc,
                        candidate_matches=sorted_cands,
                    )
                )
            else:
                entries.append(
                    ChapterDiffEntry(
                        diff_status="ambiguous",
                        old_chapter_id=best_oid,
                        new_chapter_id=n.chapter_id,
                        old_seq_index=best_old.seq_index,
                        new_seq_index=n.seq_index,
                        match_tier="ambiguous_conflict",
                        similarity_score=best_jacc,
                        candidate_matches=sorted_cands,
                    )
                )

    # Remaining unmatched chapters become DELETED (old) or ADDED (new)
    for o in old_chapters:
        if o.chapter_id not in matched_old_ids:
            entries.append(
                ChapterDiffEntry(
                    diff_status="deleted",
                    old_chapter_id=o.chapter_id,
                    new_chapter_id=None,
                    old_seq_index=o.seq_index,
                    new_seq_index=None,
                    match_tier="unmatched",
                )
            )

    for n in new_chapters:
        if n.chapter_id not in matched_new_ids:
            entries.append(
                ChapterDiffEntry(
                    diff_status="added",
                    old_chapter_id=None,
                    new_chapter_id=n.chapter_id,
                    old_seq_index=None,
                    new_seq_index=n.seq_index,
                    match_tier="unmatched",
                )
            )

    # Deterministic order: sort by new_seq_index (or old_seq_index for deletions)
    entries.sort(
        key=lambda e: (
            0 if e.new_seq_index is not None else 1,
            e.new_seq_index if e.new_seq_index is not None else (e.old_seq_index or 0),
        )
    )

    counts: dict[DiffStatusKind, int] = {
        "unchanged": 0,
        "modified": 0,
        "added": 0,
        "deleted": 0,
        "moved_or_renumbered": 0,
        "ambiguous": 0,
    }
    for entry in entries:
        counts[entry.diff_status] += 1

    mat_diffs = _diff_materials_independently(base_manifest.materials, new_materials)
    base_sha = (
        base_manifest.source_metadata.source_sha256
        if base_manifest.source_metadata is not None
        else None
    )

    return IncrementalDiffReport(
        base_import_id=base_manifest.import_id,
        base_source_sha256=base_sha,
        new_source_sha256=new_source_sha256,
        fuzzy_pool_prefilter_threshold=fuzzy_pool_prefilter_threshold,
        prefilter_applied=prefilter_applied,
        has_ambiguous_chapters=(counts["ambiguous"] > 0),
        summary_counts=counts,
        chapter_diffs=entries,
        material_diffs=mat_diffs,
    )


__all__ = [
    "ChapterContentSnapshot",
    "compute_incremental_diff",
    "load_snapshots_from_project",
]

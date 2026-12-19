"""Five-layer streaming chapter recognition state machine (stdlib-only)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from statistics import median
from typing import Final, Literal

from aj_novel_importer.core.normalizer import extract_non_whitespace_chars
from aj_novel_importer.core.numbering import parse_chapter_number
from aj_novel_importer.core.reader import StreamLine
from aj_novel_importer.exceptions import UsageOrConfigError

HeadingKind = Literal["volume", "chapter", "special"]
SegmentOwnerKind = Literal["front_matter", "volume_header", "chapter_body"]

HIGH_HEADING_CONFIDENCE: Final[float] = 0.80
LOW_CANDIDATE_FLOOR: Final[float] = 0.35
DEFAULT_MAX_HEADING_CHARS: Final[int] = 50
TOC_CLUSTER_MIN_COUNT: Final[int] = 5
TOC_MAX_GAP_NON_WS_CHARS: Final[int] = 4
OVERSIZED_FRONT_MATTER_WARN_CHARS: Final[int] = 10_000


@dataclass(frozen=True, slots=True)
class HeadingRuleSpec:
    """Declarative regular-expression rule for Layer 1 lexical heading detection."""

    name: str
    kind: HeadingKind
    pattern: re.Pattern[str]
    base_score: float = 0.85


@dataclass(frozen=True, slots=True)
class SuspectedHeadingItem:
    """Low-confidence heading candidate recorded for user audit (never silently dropped)."""

    line_no: int
    byte_start: int
    raw_line_preview: str
    confidence: float
    rejection_reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SplitDiagnostic:
    """Diagnostic warning or informational notice produced during Pass 1 splitting."""

    code: str
    severity: Literal["info", "warning"]
    message: str
    line_no: int | None = None
    byte_offset: int | None = None


@dataclass(frozen=True, slots=True)
class RawSegmentPlan:
    """Contiguous byte/line segment assigned by the Pass 1 splitter."""

    owner_kind: SegmentOwnerKind
    section_kind: Literal["front_matter", "chapter", "special"] | None
    line_start: int
    line_end: int
    byte_start: int
    byte_end: int
    non_ws_char_count: int
    volume_index: int | None
    raw_volume_label: str | None
    raw_chapter_no: str | None
    parsed_chapter_num: int | None
    raw_title: str
    clean_title: str
    heading_confidence: float


@dataclass(frozen=True, slots=True)
class SplitPlanResult:
    """Complete Pass 1 structural split plan over ``[0, total_bytes)``."""

    segments: tuple[RawSegmentPlan, ...]
    low_confidence_candidates: tuple[SuspectedHeadingItem, ...]
    diagnostics: tuple[SplitDiagnostic, ...]
    total_bytes: int
    total_lines: int
    total_non_ws_chars: int


_NUM_CHARS: Final[str] = (
    "零〇一二三四五六七八九十百千万两壹贰叁肆伍陆柒捌玖拾佰仟萬亿億廿卅卌0-9０-９"
)

DEFAULT_HEADING_RULES: Final[tuple[HeadingRuleSpec, ...]] = (
    HeadingRuleSpec(
        name="cn_volume",
        kind="volume",
        pattern=re.compile(rf"^\s*(第[{_NUM_CHARS}]+[卷部集篇季])(?:[\s：:、._—\-]+(.*))?\s*$"),
        base_score=0.88,
    ),
    HeadingRuleSpec(
        name="en_volume",
        kind="volume",
        pattern=re.compile(
            r"^\s*((?:Volume|Book|Part)\s+[IVXLCDM\d]+)(?:[\s：:._—\-]+(.*))?\s*$",
            re.IGNORECASE,
        ),
        base_score=0.88,
    ),
    HeadingRuleSpec(
        name="cn_standard_chapter",
        kind="chapter",
        pattern=re.compile(rf"^\s*(第[{_NUM_CHARS}]+[章节回话幕折])(?:[\s：:、._—\-]+(.*))?\s*$"),
        base_score=0.85,
    ),
    HeadingRuleSpec(
        name="en_standard_chapter",
        kind="chapter",
        pattern=re.compile(
            r"^\s*(Chapter\s+\d+)(?:[\s：:._—\-]+(.*))?\s*$",
            re.IGNORECASE,
        ),
        base_score=0.85,
    ),
    HeadingRuleSpec(
        name="special_section",
        kind="special",
        pattern=re.compile(
            rf"^\s*(序章|序言|楔子|引子|前言|尾声|终章|后记|番外(?:\s*[{_NUM_CHARS}]+)?|Prologue|Epilogue|Interlude)"
            r"(?:[\s：:、._—\-]+(.*))?\s*$",
            re.IGNORECASE,
        ),
        base_score=0.84,
    ),
    HeadingRuleSpec(
        name="weak_numeric_heading",
        kind="chapter",
        pattern=re.compile(r"^\s*(\d{1,4})[\s.、：:]+([^\d\s].{0,35})\s*$"),
        base_score=0.68,
    ),
)

# Broad probe catches suspicious lines like '“第一章讲的是……”' or '第一章讲的是故人'
_BROAD_SUSPICIOUS_PROBE_RE: Final[re.Pattern[str]] = re.compile(
    rf'^\s*[“"「『\'（(]*\s*(第[{_NUM_CHARS}]+[章节回卷部集篇季话幕折]|Chapter\s+\d+)(.*)$',
    re.IGNORECASE,
)

_QUOTE_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    ("“", "”"),
    ('"', '"'),
    ("「", "」"),
    ("『", "』"),
    ("'", "'"),
)
_QUOTE_OPENERS: Final[frozenset[str]] = frozenset({"“", '"', "「", "『"})
_NARRATIVE_CONTINUATION_RE: Final[re.Pattern[str]] = re.compile(
    r"^[里的中讲说写是提到告诉开始结束有在，,。！？；]"
)
_SENTENCE_PUNCT_RE: Final[re.Pattern[str]] = re.compile(r"[，,。；]|？！")


@dataclass(slots=True)
class _RawAnchor:
    line_no: int
    byte_start: int
    byte_end: int
    raw_line: str
    rule_name: str
    kind: HeadingKind
    raw_number_token: str | None
    parsed_num: int | None
    extracted_subtitle: str
    base_score: float
    reasons: list[str]
    score: float
    prev_line_blank: bool
    prev_line_len: int
    next_line_blank: bool
    non_ws_before: int
    non_ws_after: int


def compile_custom_heading_rules(
    rule_defs: Sequence[dict[str, object]],
) -> tuple[HeadingRuleSpec, ...]:
    """Compile user-supplied regex rule dictionaries into ``HeadingRuleSpec`` objects."""
    compiled: list[HeadingRuleSpec] = []
    for idx, item in enumerate(rule_defs):
        name = str(item.get("name") or f"custom_rule_{idx + 1}")
        kind_raw = str(item.get("kind") or "chapter")
        if kind_raw not in ("volume", "chapter", "special"):
            raise UsageOrConfigError(f"Invalid custom heading rule kind {kind_raw!r} in {name!r}.")
        kind: HeadingKind = kind_raw  # type: ignore[assignment]
        pattern_str = item.get("pattern")
        if not isinstance(pattern_str, str) or not pattern_str.strip():
            raise UsageOrConfigError(f"Missing regex 'pattern' in custom rule {name!r}.")
        base_raw = item.get("base_score", 0.85)
        if not isinstance(base_raw, (int, float)) or not (0.0 < float(base_raw) <= 1.0):
            raise UsageOrConfigError(f"Invalid 'base_score' in custom rule {name!r}.")
        try:
            regex = re.compile(pattern_str)
        except re.error as exc:
            raise UsageOrConfigError(
                f"Invalid regular expression in custom rule {name!r}: {exc}"
            ) from exc
        compiled.append(
            HeadingRuleSpec(name=name, kind=kind, pattern=regex, base_score=float(base_raw))
        )
    return tuple(compiled)


def _apply_layer2_line_structure_guard(
    raw_line: str,
    *,
    base_score: float,
    unseparated_tail: str | None,
    max_heading_chars: int,
) -> tuple[float, list[str]]:
    """Layer 2: inspect line length, quotes, narrative verbs, indentation, and punctuation."""
    stripped = raw_line.strip()
    score = base_score
    reasons: list[str] = []

    if len(stripped) > max_heading_chars:
        score -= 0.50
        reasons.append("HEADING_LINE_TOO_LONG")

    for open_q, close_q in _QUOTE_PAIRS:
        if stripped.startswith(open_q) and (stripped.endswith(close_q) or len(stripped) > 12):
            score -= 0.55
            reasons.append("WRAPPED_IN_QUOTES")
            break
    else:
        if stripped and stripped[0] in _QUOTE_OPENERS:
            score -= 0.45
            reasons.append("LEADING_DIALOGUE_QUOTE")

    if unseparated_tail is not None and unseparated_tail:
        if _NARRATIVE_CONTINUATION_RE.match(unseparated_tail):
            score -= 0.45
            reasons.append("NARRATIVE_CONTINUATION_WITHOUT_SEPARATOR")
        else:
            score -= 0.30
            reasons.append("MISSING_TITLE_SEPARATOR")

    if stripped.endswith("。") or ("," in stripped or "，" in stripped):
        score -= 0.32
        reasons.append("SENTENCE_PUNCTUATION_IN_HEADING")
    elif _SENTENCE_PUNCT_RE.search(stripped):
        score -= 0.25
        reasons.append("INLINE_CLAUSE_PUNCTUATION")

    if raw_line.startswith("\u3000\u3000") and len(stripped) > 22:
        score -= 0.30
        reasons.append("FULLWIDTH_PARAGRAPH_INDENT")

    return (score, reasons)


def _match_layer1_and_layer2(
    line_text: str,
    rules: Sequence[HeadingRuleSpec],
    max_heading_chars: int,
) -> tuple[str, HeadingKind, str | None, str, float, list[str]] | None:
    stripped = line_text.strip()
    if not stripped:
        return None

    for rule in rules:
        m = rule.pattern.match(line_text)
        if m is not None:
            groups = m.groups()
            token = groups[0].strip() if len(groups) >= 1 and groups[0] else stripped
            subtitle = groups[1].strip() if len(groups) >= 2 and groups[1] else ""
            score, reasons = _apply_layer2_line_structure_guard(
                line_text,
                base_score=rule.base_score,
                unseparated_tail=None,
                max_heading_chars=max_heading_chars,
            )
            return (rule.name, rule.kind, token, subtitle, score, reasons)

    # Broad fallback probe so narrative false-positives are audited instead of silently ignored
    probe = _BROAD_SUSPICIOUS_PROBE_RE.match(line_text)
    if probe is not None and len(stripped) <= max_heading_chars * 2:
        token = probe.group(1).strip()
        tail = probe.group(2)
        kind: HeadingKind = (
            "volume" if token.endswith(("卷", "部", "集", "篇", "季")) else "chapter"
        )
        score, reasons = _apply_layer2_line_structure_guard(
            line_text,
            base_score=0.78,
            unseparated_tail=tail,
            max_heading_chars=max_heading_chars,
        )
        return ("broad_suspicious_probe", kind, token, tail.strip(), score, reasons)

    return None


def _apply_layer3_context_checks(anchors: list[_RawAnchor]) -> None:
    """Layer 3: local blank-line isolation and sequential chapter-number coherence."""
    last_confirmed_chap_num: int | None = None
    saw_new_volume_since_last = False

    for idx, anc in enumerate(anchors):
        if anc.prev_line_blank or anc.next_line_blank:
            anc.score += 0.06
        elif anc.prev_line_len > 35:
            anc.score -= 0.12
            anc.reasons.append("EMBEDDED_IN_DENSE_PARAGRAPH")

        if anc.kind == "volume" and anc.score >= HIGH_HEADING_CONFIDENCE:
            saw_new_volume_since_last = True
            continue

        if anc.kind == "chapter" and anc.parsed_num is not None:
            curr_num = anc.parsed_num
            if last_confirmed_chap_num is None or saw_new_volume_since_last:
                if curr_num == 1:
                    anc.score += 0.08
            elif curr_num == last_confirmed_chap_num + 1:
                anc.score += 0.10
            elif curr_num == 1 and last_confirmed_chap_num > 1:
                # Look ahead to distinguish an implicit new volume (1 -> 2) from inline noise
                next_chap_num: int | None = None
                for nxt in anchors[idx + 1 : idx + 4]:
                    if nxt.kind == "chapter" and nxt.parsed_num is not None and nxt.score >= 0.70:
                        next_chap_num = nxt.parsed_num
                        break
                if next_chap_num == 2:
                    anc.score += 0.05
                else:
                    anc.score -= 0.25
                    anc.reasons.append("ISOLATED_NUMBER_REGRESSION")

        anc.score = round(max(0.0, min(1.0, anc.score)), 4)
        if anc.kind == "chapter" and anc.score >= HIGH_HEADING_CONFIDENCE:
            if anc.parsed_num is not None:
                last_confirmed_chap_num = anc.parsed_num
            saw_new_volume_since_last = False
        elif anc.kind in ("volume", "special"):
            anc.score = round(max(0.0, min(1.0, anc.score)), 4)


def _apply_layer4_distribution_and_toc_guard(
    anchors: list[_RawAnchor],
    total_non_ws_chars: int,
) -> list[SplitDiagnostic]:
    """Layer 4: demote contiguous TOC heading clusters and detect extreme length anomalies."""
    diagnostics: list[SplitDiagnostic] = []
    accepted = [a for a in anchors if a.score >= HIGH_HEADING_CONFIDENCE]
    if not accepted:
        return diagnostics

    # 1. Detect TOC clusters: >= 5 consecutive chapter headings with tiny body gaps (< 40 chars)
    chap_accepted = [a for a in accepted if a.kind != "volume"]
    run_start = 0
    while run_start < len(chap_accepted):
        run_end = run_start
        while run_end + 1 < len(chap_accepted):
            curr_a = chap_accepted[run_end]
            next_a = chap_accepted[run_end + 1]
            body_gap = next_a.non_ws_before - curr_a.non_ws_after
            if body_gap <= TOC_MAX_GAP_NON_WS_CHARS:
                run_end += 1
            else:
                break

        cluster_len = run_end - run_start + 1
        # Keep the final item of a TOC cluster ONLY if a real chapter body follows it;
        # otherwise demote the entire TOC block.
        if cluster_len >= TOC_CLUSTER_MIN_COUNT:
            last_in_run = chap_accepted[run_end]
            if run_end + 1 < len(chap_accepted):
                trailing_body = chap_accepted[run_end + 1].non_ws_before - last_in_run.non_ws_after
            else:
                trailing_body = total_non_ws_chars - last_in_run.non_ws_after

            demote_end = run_end - 1 if trailing_body > 200 else run_end
            if demote_end - run_start + 1 >= TOC_CLUSTER_MIN_COUNT - 1:
                for idx in range(run_start, demote_end + 1):
                    target = chap_accepted[idx]
                    target.score = 0.45
                    target.reasons.append("TOC_CLUSTER_DEMOTED")
                start_ln = chap_accepted[run_start].line_no
                end_ln = chap_accepted[demote_end].line_no
                count_ln = demote_end - run_start + 1
                diagnostics.append(
                    SplitDiagnostic(
                        code="TOC_CLUSTER_DEMOTED",
                        severity="info",
                        message=(
                            f"Demoted {count_ln} consecutive TOC-like heading lines "
                            f"(lines {start_ln}..{end_ln})."
                        ),
                        line_no=start_ln,
                        byte_offset=chap_accepted[run_start].byte_start,
                    )
                )
        run_start = run_end + 1

    # 2. Global chapter body length distribution plausibility check
    final_chapters = [
        a for a in anchors if a.score >= HIGH_HEADING_CONFIDENCE and a.kind != "volume"
    ]
    if len(final_chapters) >= 3:
        lengths: list[int] = []
        for idx, curr_a in enumerate(final_chapters):
            end_non_ws = (
                final_chapters[idx + 1].non_ws_before
                if idx + 1 < len(final_chapters)
                else total_non_ws_chars
            )
            lengths.append(max(0, end_non_ws - curr_a.non_ws_after))

        med_len = float(median(lengths))
        oversize_threshold = max(20_000.0, 5.0 * med_len)
        for curr_a, body_len in zip(final_chapters, lengths, strict=True):
            if body_len > oversize_threshold:
                diagnostics.append(
                    SplitDiagnostic(
                        code="SUSPECTED_MISSED_SPLIT",
                        severity="warning",
                        message=(
                            f"Chapter at line {curr_a.line_no} has {body_len} non-whitespace chars "
                            f"(median={int(med_len)}), suggesting a potentially missed split."
                        ),
                        line_no=curr_a.line_no,
                        byte_offset=curr_a.byte_start,
                    )
                )
            elif med_len >= 500.0 and body_len < 20 and curr_a.kind == "chapter":
                diagnostics.append(
                    SplitDiagnostic(
                        code="TINY_CHAPTER_BODY",
                        severity="warning",
                        message=(
                            f"Chapter at line {curr_a.line_no} contains only {body_len} body chars."
                        ),
                        line_no=curr_a.line_no,
                        byte_offset=curr_a.byte_start,
                    )
                )

    return diagnostics


def split_stream_pass1(
    lines: Iterable[StreamLine],
    *,
    custom_rules: Sequence[HeadingRuleSpec] = (),
    include_default_rules: bool = True,
    max_heading_chars: int = DEFAULT_MAX_HEADING_CHARS,
) -> SplitPlanResult:
    """Execute Pass 1 streaming structural recognition over ``StreamLine`` items.

    Memory complexity is ``O(candidate_headings)``; body line strings are never retained.
    """
    if max_heading_chars < 10:
        raise UsageOrConfigError("max_heading_chars must be >= 10.")

    active_rules: tuple[HeadingRuleSpec, ...] = (
        (*custom_rules, *DEFAULT_HEADING_RULES) if include_default_rules else tuple(custom_rules)
    )
    if not active_rules:
        raise UsageOrConfigError("At least one heading rule must be active.")

    anchors: list[_RawAnchor] = []
    pending_next_blank_anchor: _RawAnchor | None = None

    total_bytes = 0
    total_lines = 0
    cumulative_non_ws = 0
    prev_line_blank = True
    prev_line_len = 0

    for sline in lines:
        total_lines = sline.line_no
        total_bytes = sline.byte_end
        stripped = sline.text.strip()
        is_blank = len(stripped) == 0

        if pending_next_blank_anchor is not None:
            pending_next_blank_anchor.next_line_blank = is_blank
            pending_next_blank_anchor = None

        non_ws_in_line = len(extract_non_whitespace_chars(sline.text))
        non_ws_before = cumulative_non_ws
        cumulative_non_ws += non_ws_in_line
        non_ws_after = cumulative_non_ws

        matched = _match_layer1_and_layer2(sline.text, active_rules, max_heading_chars)
        if matched is not None:
            rule_name, kind, token, subtitle, l2_score, reasons = matched
            parsed_num = parse_chapter_number(token) if kind != "special" else None
            anc = _RawAnchor(
                line_no=sline.line_no,
                byte_start=sline.byte_start,
                byte_end=sline.byte_end,
                raw_line=stripped,
                rule_name=rule_name,
                kind=kind,
                raw_number_token=token,
                parsed_num=parsed_num,
                extracted_subtitle=subtitle,
                base_score=l2_score,
                reasons=reasons,
                score=l2_score,
                prev_line_blank=prev_line_blank,
                prev_line_len=prev_line_len,
                next_line_blank=True,
                non_ws_before=non_ws_before,
                non_ws_after=non_ws_after,
            )
            anchors.append(anc)
            pending_next_blank_anchor = anc

        prev_line_blank = is_blank
        prev_line_len = len(stripped)

    if total_bytes == 0:
        return SplitPlanResult(
            segments=(),
            low_confidence_candidates=(),
            diagnostics=(),
            total_bytes=0,
            total_lines=0,
            total_non_ws_chars=0,
        )

    _apply_layer3_context_checks(anchors)
    diagnostics = _apply_layer4_distribution_and_toc_guard(anchors, cumulative_non_ws)

    # Layer 5: Partition into confirmed boundary anchors and low-confidence audit items
    # Zero-Silent-Drop Policy: every candidate that matched Layer 1 or the heading probe
    # but scored below HIGH_HEADING_CONFIDENCE is recorded with exact line_no and reasons.
    confirmed: list[_RawAnchor] = []
    suspected: list[SuspectedHeadingItem] = []
    for anc in anchors:
        if anc.score >= HIGH_HEADING_CONFIDENCE:
            confirmed.append(anc)
        else:
            reasons_tuple = tuple(anc.reasons) if anc.reasons else ("BELOW_CONFIDENCE_THRESHOLD",)
            suspected.append(
                SuspectedHeadingItem(
                    line_no=anc.line_no,
                    byte_start=anc.byte_start,
                    raw_line_preview=anc.raw_line[:120],
                    confidence=anc.score,
                    rejection_reasons=reasons_tuple,
                )
            )

    segments: list[RawSegmentPlan] = []
    if not confirmed:
        # Entire file falls into front_matter without losing a single byte
        segments.append(
            RawSegmentPlan(
                owner_kind="front_matter",
                section_kind="front_matter",
                line_start=1,
                line_end=total_lines,
                byte_start=0,
                byte_end=total_bytes,
                non_ws_char_count=cumulative_non_ws,
                volume_index=None,
                raw_volume_label=None,
                raw_chapter_no=None,
                parsed_chapter_num=None,
                raw_title="front_matter",
                clean_title="front_matter",
                heading_confidence=1.0,
            )
        )
        if cumulative_non_ws >= OVERSIZED_FRONT_MATTER_WARN_CHARS:
            diagnostics.append(
                SplitDiagnostic(
                    code="OVERSIZED_FRONT_MATTER_POSSIBLE_RULE_MISS",
                    severity="warning",
                    message=(
                        f"No headings matched across {cumulative_non_ws} non-whitespace chars; "
                        "entire source assigned to front_matter."
                    ),
                    line_no=1,
                    byte_offset=0,
                )
            )
        return SplitPlanResult(
            segments=tuple(segments),
            low_confidence_candidates=tuple(suspected),
            diagnostics=tuple(diagnostics),
            total_bytes=total_bytes,
            total_lines=total_lines,
            total_non_ws_chars=cumulative_non_ws,
        )

    # Leading front_matter [0, first_confirmed.byte_start)
    first = confirmed[0]
    if first.byte_start > 0:
        segments.append(
            RawSegmentPlan(
                owner_kind="front_matter",
                section_kind="front_matter",
                line_start=1,
                line_end=max(1, first.line_no - 1),
                byte_start=0,
                byte_end=first.byte_start,
                non_ws_char_count=first.non_ws_before,
                volume_index=None,
                raw_volume_label=None,
                raw_chapter_no=None,
                parsed_chapter_num=None,
                raw_title="front_matter",
                clean_title="front_matter",
                heading_confidence=1.0,
            )
        )
        if first.non_ws_before >= OVERSIZED_FRONT_MATTER_WARN_CHARS and len(confirmed) < 3:
            diagnostics.append(
                SplitDiagnostic(
                    code="OVERSIZED_FRONT_MATTER_POSSIBLE_RULE_MISS",
                    severity="warning",
                    message=(
                        f"Large front_matter ({first.non_ws_before} chars) "
                        "with few detected chapters."
                    ),
                    line_no=1,
                    byte_offset=0,
                )
            )

    current_vol_index: int | None = None
    current_vol_label: str | None = None

    for idx, anc in enumerate(confirmed):
        seg_byte_end = confirmed[idx + 1].byte_start if idx + 1 < len(confirmed) else total_bytes
        seg_line_end = (
            max(anc.line_no, confirmed[idx + 1].line_no - 1)
            if idx + 1 < len(confirmed)
            else total_lines
        )
        seg_non_ws_end = (
            confirmed[idx + 1].non_ws_before if idx + 1 < len(confirmed) else cumulative_non_ws
        )
        seg_non_ws = seg_non_ws_end - anc.non_ws_before

        if anc.kind == "volume":
            current_vol_index = 1 if current_vol_index is None else current_vol_index + 1
            current_vol_label = anc.raw_line
            clean_vol = anc.extracted_subtitle if anc.extracted_subtitle else anc.raw_line
            segments.append(
                RawSegmentPlan(
                    owner_kind="volume_header",
                    section_kind=None,
                    line_start=anc.line_no,
                    line_end=seg_line_end,
                    byte_start=anc.byte_start,
                    byte_end=seg_byte_end,
                    non_ws_char_count=seg_non_ws,
                    volume_index=current_vol_index,
                    raw_volume_label=current_vol_label,
                    raw_chapter_no=anc.raw_number_token,
                    parsed_chapter_num=anc.parsed_num,
                    raw_title=anc.raw_line,
                    clean_title=clean_vol,
                    heading_confidence=anc.score,
                )
            )
        else:
            sec_kind: Literal["chapter", "special"] = (
                "special" if anc.kind == "special" else "chapter"
            )
            clean_title = (
                anc.extracted_subtitle
                if anc.extracted_subtitle
                else (anc.raw_number_token or anc.raw_line)
            )
            segments.append(
                RawSegmentPlan(
                    owner_kind="chapter_body",
                    section_kind=sec_kind,
                    line_start=anc.line_no,
                    line_end=seg_line_end,
                    byte_start=anc.byte_start,
                    byte_end=seg_byte_end,
                    non_ws_char_count=seg_non_ws,
                    volume_index=current_vol_index,
                    raw_volume_label=current_vol_label,
                    raw_chapter_no=anc.raw_number_token,
                    parsed_chapter_num=anc.parsed_num,
                    raw_title=anc.raw_line,
                    clean_title=clean_title,
                    heading_confidence=anc.score,
                )
            )

    # Guarantee deterministic clean_title fallback if empty
    normalized_segments = tuple(
        replace(s, clean_title=s.raw_title) if not s.clean_title else s for s in segments
    )

    return SplitPlanResult(
        segments=normalized_segments,
        low_confidence_candidates=tuple(suspected),
        diagnostics=tuple(diagnostics),
        total_bytes=total_bytes,
        total_lines=total_lines,
        total_non_ws_chars=cumulative_non_ws,
    )


__all__ = [
    "DEFAULT_HEADING_RULES",
    "DEFAULT_MAX_HEADING_CHARS",
    "HIGH_HEADING_CONFIDENCE",
    "LOW_CANDIDATE_FLOOR",
    "HeadingKind",
    "HeadingRuleSpec",
    "RawSegmentPlan",
    "SegmentOwnerKind",
    "SplitDiagnostic",
    "SplitPlanResult",
    "SuspectedHeadingItem",
    "compile_custom_heading_rules",
    "split_stream_pass1",
]

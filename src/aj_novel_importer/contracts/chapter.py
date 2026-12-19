"""Chapter, suspected heading candidate, and batch plan Pydantic v2 contracts."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class StrictContractModel(BaseModel):
    """Base contract model enforcing strict schema validation and immutability."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class SuspectedHeadingCandidate(StrictContractModel):
    """Low-confidence heading candidate preserved for audit and manual correction."""

    line_no: int = Field(ge=1)
    byte_start: int = Field(ge=0)
    raw_line_preview: str
    confidence: float = Field(ge=0.0, le=1.0)
    rejection_reasons: list[str] = Field(min_length=1)


class ChapterRecord(StrictContractModel):
    """Canonical chapter provenance and multi-layer fingerprint contract.

    Review Revisions #2 & #3:
    - ``chapter_id`` is a stable logical identifier permanently decoupled from ``seq_index``
      so mid-book chapter insertions never invalidate existing ``chapter_id`` bindings.
    - Cross-field validator strictly enforces ``byte_end > byte_start`` and
      ``line_end >= line_start``.
    """

    chapter_id: str = Field(pattern=r"^ch_[A-Za-z0-9_]+$")
    seq_index: int = Field(ge=0)
    section_kind: Literal["front_matter", "chapter", "special"]
    volume_index: int | None = Field(default=None, ge=1)
    raw_volume_label: str | None = None
    raw_chapter_no: str | None = None
    parsed_chapter_num: int | None = None
    raw_title: str = Field(min_length=1)
    clean_title: str = Field(min_length=1)
    rel_path: str = Field(min_length=1)
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    byte_start: int = Field(ge=0)
    byte_end: int = Field(gt=0)
    raw_char_count: int = Field(ge=0)
    cjk_char_count: int = Field(ge=0)
    raw_slice_sha256: Sha256Hex
    chapter_sha256: Sha256Hex
    normalized_sha256: Sha256Hex
    heading_confidence: float = Field(ge=0.0, le=1.0)
    applied_correction_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_chapter_bounds_and_section(self) -> ChapterRecord:
        if self.byte_end <= self.byte_start:
            raise ValueError(
                f"ChapterRecord '{self.chapter_id}' requires byte_end ({self.byte_end}) "
                f"> byte_start ({self.byte_start})."
            )
        if self.line_end < self.line_start:
            raise ValueError(
                f"ChapterRecord '{self.chapter_id}' requires line_end ({self.line_end}) "
                f">= line_start ({self.line_start})."
            )
        if self.section_kind == "front_matter" and self.seq_index != 0:
            raise ValueError("front_matter ChapterRecord must have seq_index == 0.")
        if self.section_kind != "front_matter" and self.seq_index < 1:
            raise ValueError(
                f"Non-front_matter ChapterRecord '{self.chapter_id}' must have seq_index >= 1."
            )
        if self.cjk_char_count > self.raw_char_count:
            raise ValueError("cjk_char_count cannot exceed raw_char_count.")
        return self


class BatchPlan(StrictContractModel):
    """Downstream processing batch plan referencing chapter IDs without copying body text."""

    batch_id: str = Field(min_length=1)
    target_batch_chars: int = Field(gt=0)
    seq_start: int = Field(ge=0)
    seq_end: int = Field(ge=0)
    chapter_ids: list[str] = Field(min_length=1)
    chapter_count: int = Field(ge=1)
    total_raw_chars: int = Field(ge=0)
    total_cjk_chars: int = Field(ge=0)
    is_oversized_single_chapter: bool
    batch_fingerprint: Sha256Hex

    @model_validator(mode="after")
    def validate_batch_constraints(self) -> BatchPlan:
        if self.seq_end < self.seq_start:
            raise ValueError("BatchPlan requires seq_end >= seq_start.")
        if self.chapter_count != len(self.chapter_ids):
            raise ValueError("BatchPlan chapter_count must equal len(chapter_ids).")
        if self.is_oversized_single_chapter:
            if self.chapter_count != 1:
                raise ValueError("Oversized batch must contain exactly 1 chapter.")
            if self.total_raw_chars <= self.target_batch_chars:
                raise ValueError(
                    "is_oversized_single_chapter=True requires "
                    "total_raw_chars > target_batch_chars."
                )
        elif self.total_raw_chars > self.target_batch_chars:
            raise ValueError(
                "Multi-chapter or non-oversized batch cannot exceed target_batch_chars."
            )
        return self


__all__ = [
    "BatchPlan",
    "ChapterRecord",
    "Sha256Hex",
    "StrictContractModel",
    "SuspectedHeadingCandidate",
]

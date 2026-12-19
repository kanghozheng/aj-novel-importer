"""Auxiliary project material Pydantic v2 contract with anti-assumption enforcement."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from aj_novel_importer.contracts.chapter import Sha256Hex, StrictContractModel

MaterialTypeKind = Literal[
    "outline",
    "worldbuilding",
    "character_sheet",
    "timeline",
    "style_note",
    "reference_doc",
    "unconfirmed",
]

MaterialImportStatusKind = Literal[
    "imported",
    "deduplicated_alias",
    "skipped_unsupported",
    "failed",
]


class MaterialRecord(StrictContractModel):
    """Registered auxiliary material metadata under ``project_materials/``."""

    material_id: str = Field(pattern=r"^mat_[A-Za-z0-9_]+$")
    material_type: MaterialTypeKind
    inferred_type_hint: str | None = None
    user_confirmed_type: bool
    original_filename: str = Field(min_length=1)
    rel_path: str | None = None
    source_sha256: Sha256Hex
    file_size: int = Field(ge=0)
    detected_encoding: str | None = None
    import_status: MaterialImportStatusKind
    duplicate_of_material_id: str | None = None

    @model_validator(mode="after")
    def enforce_anti_assumption_and_status_invariants(self) -> MaterialRecord:
        if not self.user_confirmed_type and self.material_type != "unconfirmed":
            raise ValueError(
                "When user_confirmed_type is False, material_type MUST be 'unconfirmed' "
                "(filename heuristics belong only in inferred_type_hint)."
            )
        if self.user_confirmed_type and self.material_type == "unconfirmed":
            raise ValueError(
                "When user_confirmed_type is True, material_type cannot be 'unconfirmed'."
            )
        if self.import_status == "imported" and not self.rel_path:
            raise ValueError("Imported MaterialRecord requires a non-empty rel_path.")
        if self.import_status == "deduplicated_alias":
            if not self.duplicate_of_material_id:
                raise ValueError(
                    "deduplicated_alias MaterialRecord requires duplicate_of_material_id."
                )
        elif self.duplicate_of_material_id is not None:
            raise ValueError(
                "duplicate_of_material_id is only allowed when "
                "import_status == 'deduplicated_alias'."
            )
        return self


__all__ = [
    "MaterialImportStatusKind",
    "MaterialRecord",
    "MaterialTypeKind",
]

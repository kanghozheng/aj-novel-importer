"""Integration tests for generic vs aj-novel adapters, verbatim .md content, and Clean-Room."""

from __future__ import annotations

from pathlib import Path

import pytest

from aj_novel_importer.adapters.base import resolve_safe_relative_path
from aj_novel_importer.config import ImportConfig
from aj_novel_importer.exceptions import UsageOrConfigError
from aj_novel_importer.services import import_project

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


def test_generic_vs_aj_novel_adapter_isolation_and_verbatim_md_content(
    tmp_path: Path,
) -> None:
    src = FIXTURES_DIR / "sample_two_volume_novel.txt"
    gen_out = tmp_path / "generic_proj"
    aj_out = tmp_path / "aj_proj"

    gen_res = import_project(ImportConfig(source_path=src, output_dir=gen_out, profile="generic"))
    aj_res = import_project(ImportConfig(source_path=src, output_dir=aj_out, profile="aj-novel"))

    # 1. Generic profile produces .txt and NO novel-specific workspace directories
    assert gen_res.manifest.project_metadata.chapter_ext == "txt"
    assert gen_res.manifest.project_metadata.derived_workspace_dirs == []
    assert (gen_out / "正文").is_dir()
    assert (gen_out / "project_materials").is_dir()
    assert not (gen_out / "待确认").exists()
    assert not (gen_out / "审读").exists()
    assert not (gen_out / "workspace_meta.json").exists()
    assert all(ch.rel_path.endswith(".txt") for ch in gen_res.manifest.chapters)

    # 2. aj-novel profile produces .md with 100% verbatim raw text (zero added '# ' headers!)
    assert aj_res.manifest.project_metadata.chapter_ext == "md"
    assert aj_res.manifest.project_metadata.derived_workspace_dirs == ["待确认", "审读"]
    assert (aj_out / "待确认" / "PLACEHOLDER.md").is_file()
    assert (aj_out / "审读" / "PLACEHOLDER.md").is_file()
    assert (aj_out / "workspace_meta.json").is_file()

    for gen_ch, aj_ch in zip(gen_res.manifest.chapters, aj_res.manifest.chapters, strict=True):
        assert aj_ch.rel_path.endswith(".md")
        gen_bytes = (gen_out / gen_ch.rel_path).read_bytes()
        aj_bytes = (aj_out / aj_ch.rel_path).read_bytes()
        assert gen_bytes == aj_bytes
        assert not aj_bytes.decode("utf-8").startswith("#")


def test_external_template_dir_mount_and_evidence_overwrite_protection(
    tmp_path: Path,
) -> None:
    src = FIXTURES_DIR / "sample_two_volume_novel.txt"

    # Valid user template directory
    tpl_dir = tmp_path / "my_local_templates"
    (tpl_dir / "custom_notes").mkdir(parents=True)
    (tpl_dir / "00-project-card.md").write_text("User custom template\n", encoding="utf-8")
    (tpl_dir / "custom_notes" / "guide.md").write_text("Local guide\n", encoding="utf-8")

    mounted_out = tmp_path / "mounted_proj"
    res = import_project(
        ImportConfig(
            source_path=src,
            output_dir=mounted_out,
            profile="aj-novel",
            template_dir=tpl_dir,
        )
    )
    assert res.manifest.project_metadata.external_template_applied is True
    assert (mounted_out / "00-project-card.md").read_text(encoding="utf-8") == (
        "User custom template\n"
    )
    assert (mounted_out / "custom_notes" / "guide.md").is_file()

    # Malicious/conflicting template attempting to overwrite read-only evidence directory
    bad_tpl = tmp_path / "bad_template"
    (bad_tpl / "正文").mkdir(parents=True)
    (bad_tpl / "正文" / "injected.md").write_text("poison", encoding="utf-8")

    with pytest.raises(UsageOrConfigError):
        import_project(
            ImportConfig(
                source_path=src,
                output_dir=tmp_path / "blocked_proj",
                profile="aj-novel",
                template_dir=bad_tpl,
            )
        )

    # Path traversal protection
    with pytest.raises(UsageOrConfigError):
        resolve_safe_relative_path(mounted_out, "../escape.txt")

"""AST static architecture boundary guards and base config/exception tests."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from aj_novel_importer.config import ImportConfig, default_chapter_ext_for_profile
from aj_novel_importer.exceptions import (
    EXIT_CAPACITY_BLOCKED,
    EXIT_ENCODING_BLOCKED,
    EXIT_INTEGRITY_FAILED,
    EXIT_INTERNAL_ERROR,
    EXIT_OK,
    EXIT_OK_WITH_WARNINGS,
    EXIT_TARGET_CONFLICT_OR_LOCKED,
    EXIT_USAGE_OR_CONFIG_ERROR,
    ExitCode,
    UsageOrConfigError,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_PACKAGE_DIR = REPO_ROOT / "src" / "aj_novel_importer"

FORBIDDEN_THIRD_PARTY_PREFIXES = (
    "pydantic",
    "pydantic_core",
    "typer",
    "click",
    "yaml",
)
FORBIDDEN_UPPER_LAYERS = (
    "aj_novel_importer.contracts",
    "aj_novel_importer.adapters",
    "aj_novel_importer.services",
    "aj_novel_importer.cli",
)


def _collect_imported_modules(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
    return imported


def test_core_and_analysis_have_zero_forbidden_imports() -> None:
    """Enforce pure-stdlib domain core: zero pydantic/typer/yaml or upper-layer imports."""
    for layer_name in ("core", "analysis"):
        layer_dir = SRC_PACKAGE_DIR / layer_name
        py_files = sorted(layer_dir.glob("*.py"))
        assert len(py_files) >= 5, f"Expected modules inside {layer_dir}"

        for py_file in py_files:
            modules = _collect_imported_modules(py_file)
            for mod in modules:
                assert not mod.startswith(FORBIDDEN_THIRD_PARTY_PREFIXES), (
                    f"{py_file.name} in {layer_name}/ illegally imports third-party module {mod!r}"
                )
                assert not mod.startswith(FORBIDDEN_UPPER_LAYERS), (
                    f"{py_file.name} in {layer_name}/ illegally imports upper layer {mod!r}"
                )
                if layer_name == "core":
                    assert not mod.startswith("aj_novel_importer.analysis"), (
                        f"core/{py_file.name} must not reverse-import analysis module {mod!r}"
                    )


def test_only_cli_module_imports_typer_and_adapters_do_not_import_services() -> None:
    """Enforce CLI isolation (typer confined solely to cli.py) and adapter DAG boundaries."""
    all_py_files = sorted(SRC_PACKAGE_DIR.rglob("*.py"))
    assert len(all_py_files) >= 25

    for py_file in all_py_files:
        rel_posix = py_file.relative_to(SRC_PACKAGE_DIR).as_posix()
        modules = _collect_imported_modules(py_file)

        for mod in modules:
            if rel_posix != "cli.py":
                assert not mod.startswith(("typer", "click")), (
                    f"{rel_posix} must not import CLI framework module {mod!r} (only cli.py may)"
                )
            if rel_posix.startswith("adapters/"):
                assert not mod.startswith(
                    ("aj_novel_importer.services", "aj_novel_importer.cli")
                ), f"{rel_posix} must not reverse-import upper layer {mod!r}"


def test_profile_decoupled_chapter_extensions_and_config_defaults() -> None:
    """Verify Review Revisions #1 and #4 in ImportConfig."""
    assert default_chapter_ext_for_profile("aj-novel") == "md"
    assert default_chapter_ext_for_profile("generic") == "txt"

    aj_cfg = ImportConfig(profile="aj-novel")
    assert aj_cfg.chapter_ext == "md"
    assert aj_cfg.dry_run is False
    assert aj_cfg.fuzzy_pool_prefilter_threshold == 200

    gen_cfg = ImportConfig(profile="generic")
    assert gen_cfg.chapter_ext == "txt"

    override_cfg = ImportConfig(profile="aj-novel", chapter_ext="txt")
    assert override_cfg.chapter_ext == "txt"

    with pytest.raises(UsageOrConfigError) as exc_info:
        ImportConfig(profile="generic", template_dir=Path("some_templates"))
    assert exc_info.value.exit_code == EXIT_USAGE_OR_CONFIG_ERROR


def test_standardized_exit_code_matrix() -> None:
    assert ExitCode.OK == EXIT_OK == 0
    assert ExitCode.INTERNAL_ERROR == EXIT_INTERNAL_ERROR == 1
    assert ExitCode.USAGE_OR_CONFIG_ERROR == EXIT_USAGE_OR_CONFIG_ERROR == 2
    assert ExitCode.ENCODING_BLOCKED == EXIT_ENCODING_BLOCKED == 3
    assert ExitCode.CAPACITY_BLOCKED == EXIT_CAPACITY_BLOCKED == 4
    assert ExitCode.INTEGRITY_FAILED == EXIT_INTEGRITY_FAILED == 5
    assert ExitCode.TARGET_CONFLICT_OR_LOCKED == EXIT_TARGET_CONFLICT_OR_LOCKED == 6
    assert ExitCode.OK_WITH_WARNINGS == EXIT_OK_WITH_WARNINGS == 10

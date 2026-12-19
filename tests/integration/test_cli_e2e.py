"""End-to-end CLI tests covering preview, import, check, and the full exit-code matrix."""

from __future__ import annotations

import json
from pathlib import Path

from aj_novel_importer.cli import run_cli
from aj_novel_importer.exceptions import (
    EXIT_CAPACITY_BLOCKED,
    EXIT_ENCODING_BLOCKED,
    EXIT_INTEGRITY_FAILED,
    EXIT_OK,
    EXIT_OK_WITH_WARNINGS,
    EXIT_TARGET_CONFLICT_OR_LOCKED,
    EXIT_USAGE_OR_CONFIG_ERROR,
)

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


def test_cli_preview_dry_run_import_check_and_strict_warnings(tmp_path: Path) -> None:
    src = FIXTURES_DIR / "sample_two_volume_novel.txt"
    outline = FIXTURES_DIR / "sample_outline.md"
    report_json = tmp_path / "preview_manifest.json"
    out_dir = tmp_path / "imported_book"

    # 1. preview writes report_out JSON without creating project directory
    code_prev = run_cli(
        [
            "preview",
            "--source",
            str(src),
            "--report-out",
            str(report_json),
            "--materials",
            str(outline),
            "--material-type",
            "sample_outline.md=outline",
            "--outline-status",
            "complete",
        ]
    )
    assert code_prev == EXIT_OK
    assert report_json.exists()
    assert not out_dir.exists()

    # 2. preview --strict-warnings returns 10 due to low-confidence dialogue line in fixture
    code_prev_strict = run_cli(["preview", "--source", str(src), "--strict-warnings"])
    assert code_prev_strict == EXIT_OK_WITH_WARNINGS

    # 3. import --dry-run executes zero staging or target writes
    code_dry = run_cli(
        [
            "import",
            "--source",
            str(src),
            "--output",
            str(out_dir),
            "--dry-run",
        ]
    )
    assert code_dry == EXIT_OK
    assert not out_dir.exists()
    assert list(tmp_path.glob(".aj_staging_*")) == []

    # 4. real import succeeds with exit code 0
    code_imp = run_cli(
        [
            "import",
            "--source",
            str(src),
            "--output",
            str(out_dir),
            "--materials",
            str(outline),
            "--material-type",
            "outline",
            "--outline-status",
            "complete",
        ]
    )
    assert code_imp == EXIT_OK
    assert (out_dir / "import_manifest.json").exists()
    assert (out_dir / "import_report.md").exists()

    # 5. check succeeds with exit code 0
    code_chk = run_cli(["check", str(out_dir)])
    assert code_chk == EXIT_OK

    # 6. existing target without --force returns EXIT_TARGET_CONFLICT_OR_LOCKED (6)
    code_conflict = run_cli(["import", "--source", str(src), "--output", str(out_dir)])
    assert code_conflict == EXIT_TARGET_CONFLICT_OR_LOCKED

    # 7. existing target WITH --force safely replaces and returns 0 (or 10 under --strict-warnings)
    code_force_strict = run_cli(
        [
            "import",
            "--source",
            str(src),
            "--output",
            str(out_dir),
            "--force",
            "--strict-warnings",
        ]
    )
    assert code_force_strict == EXIT_OK_WITH_WARNINGS


def test_cli_exit_codes_for_usage_encoding_capacity_and_tampering(tmp_path: Path) -> None:
    src = FIXTURES_DIR / "sample_two_volume_novel.txt"

    # Exit Code 2: CLI usage errors (unknown flag, missing inputs, conflicting global material-type)
    assert run_cli(["--unknown-flag-xyz"]) == EXIT_USAGE_OR_CONFIG_ERROR
    assert run_cli(["preview"]) == EXIT_USAGE_OR_CONFIG_ERROR
    assert run_cli(["check"]) == EXIT_USAGE_OR_CONFIG_ERROR
    assert (
        run_cli(
            [
                "preview",
                "--source",
                str(src),
                "--material-type",
                "outline",
                "--material-type",
                "timeline",
            ]
        )
        == EXIT_USAGE_OR_CONFIG_ERROR
    )

    # Exit Code 3: Encoding ambiguity / corrupt stream bytes
    corrupt_src = tmp_path / "corrupt.txt"
    corrupt_src.write_bytes("第一章 正常标题\n正文".encode() + b"\xff\xfe\xfd")
    assert (
        run_cli(["preview", "--source", str(corrupt_src), "--encoding", "utf-8"])
        == EXIT_ENCODING_BLOCKED
    )

    # Exit Code 4: Capacity limit exceeded (--max-chapters 2 on 4-chapter novel)
    assert (
        run_cli(["preview", "--source", str(src), "--max-chapters", "2"]) == EXIT_CAPACITY_BLOCKED
    )

    # Exit Code 5: Tampering with exported read-only chapter evidence caught by 'check'
    proj_dir = tmp_path / "tamper_proj"
    assert run_cli(["import", "--source", str(src), "--output", str(proj_dir)]) == EXIT_OK
    manifest_data = json.loads((proj_dir / "import_manifest.json").read_text(encoding="utf-8"))
    first_rel = manifest_data["chapters"][1]["rel_path"]
    chapter_file = proj_dir / first_rel
    chapter_file.write_text(chapter_file.read_text(encoding="utf-8") + "篡改一字", encoding="utf-8")

    assert run_cli(["check", "--project-dir", str(proj_dir)]) == EXIT_INTEGRITY_FAILED

    # Version flag and custom --rules YAML check
    assert run_cli(["--version"]) == EXIT_OK
    custom_src = tmp_path / "custom_acts.txt"
    custom_src.write_text(
        "【第一幕】序曲\n幕一正文。\n\n【第二幕】高潮\n幕二正文。\n", encoding="utf-8"
    )
    rules_yaml = FIXTURES_DIR / "custom_heading_rules.yaml"
    assert run_cli(["preview", "--source", str(custom_src), "--rules", str(rules_yaml)]) == EXIT_OK

# CLI Reference (`aj-novel-import`)

Console entrypoint: `aj-novel-import` (also invocable via `python -m aj_novel_importer`).

## 1. Subcommands

### `preview` — Read-only pre-flight scan
Evaluates encoding confidence, Pass 1 five-layer chapter splitting, capacity limits, auxiliary materials, and batch planning **without creating or modifying any project directory**.

```bash
aj-novel-import preview --source novel.txt
aj-novel-import preview --source novel.txt --report-out preview_manifest.json --strict-warnings
```

### `import` — Streaming ETL & atomic project initialization
Supports narrative-only imports, narrative + materials imports, and materials-only bootstraps (no `--source`).

```bash
# Default aj-novel profile (exports verbatim .md chapters + Clean-Room workspace placeholders)
aj-novel-import import --source novel.txt --output ./my_book \
  --materials ./outline.md --material-type outline.md=outline \
  --outline-status complete

# Generic profile (exports core ETL layer only with .txt chapters)
aj-novel-import import --source novel.txt --output ./etl_out --profile generic

# Full validation in memory with zero staging writes
aj-novel-import import --source novel.txt --output ./my_book --dry-run

# Whole-tree replacement with retained backup on an existing target directory
aj-novel-import import --source novel.txt --output ./my_book --force
```

### `recover` in the local development build

Import each revision into a fresh directory and compare chapters after `check`. Keep creative work separate. The importer does not infer narrative state or merge edits. The companion AJ index needs a fresh sync after upgrading to recognize both Markdown and generic TXT chapters.

`--force` retains the previous tree in a sibling `.aj_backup_*`. A root `01-项目状态.md` or non-placeholder files under `待确认/` or `审读/` block replacement with exit 6. Other custom files may remain only in the backup.

Stop all writers before running `python -m aj_novel_importer recover ./my_book` followed by `python -m aj_novel_importer check ./my_book`. Recovery needs one matching journal. It verifies an existing target or validates and restores the backup if the target is missing. Success archives the journal as `.resolved` and leaves staging for review. On failure preserve all artifacts for manual inspection.

### `check` — Offline integrity & crash-journal audit
Validates `import_manifest.json` against Pydantic v2 invariants, re-hashes every exported chapter (`chapter_sha256`) and material (`source_sha256`), checks immutable evidence directories, and detects leftover `.aj_recovery_*.json` journals in the parent directory.

```bash
aj-novel-import check ./my_book
aj-novel-import check --project-dir ./my_book --strict-warnings
```

## 2. Complete Flag Matrix

| Flag | Type | Default | Commands | Description |
| :--- | :--- | :--- | :--- | :--- |
| `--source`, `-s` | `Path` | `None` | `preview`, `import` | Raw long-form narrative source file |
| `--output`, `-o` | `Path` | *(required)* | `import`, `check` | Target project directory (`check` also accepts positional dir) |
| `--report-out` | `Path` | `None` | `preview` | JSON report path. Must not alias any input, including via hard links or symlinks. |
| `--profile` | `aj-novel \| generic` | `aj-novel` | `preview`, `import` | Project layout profile |
| `--chapter-ext` | `md \| txt` | profile default | `preview`, `import` | Override exported chapter extension (content stays verbatim) |
| `--encoding` | `str` | `auto` | `preview`, `import` | Explicit encoding (still strictly verified end-to-end) |
| `--target-batch-chars` | `int` | `30000` | `preview`, `import` | Raw-character target per chapter-atomic batch |
| `--rules` | `Path` | `None` | `preview`, `import` | Custom heading regex rules file (JSON/YAML) |
| `--corrections` | `Path` | `None` | `preview`, `import` | Manual `CorrectionConfig` file (JSON/YAML) |
| `--template-dir` | `Path` | `None` | `import` | Optional local template directory (`aj-novel` profile only) |
| `--materials` | `list[Path]` | `[]` | `preview`, `import` | Repeatable auxiliary material file or directory |
| `--material-type` | `list[str]` | `[]` | `preview`, `import` | Confirm type (`outline` or `file.md=outline`) |
| `--outline-status` | `complete \| partial \| none \| unknown` | `unknown` | `preview`, `import` | Author outline completeness signal |
| `--dry-run` | `bool` | `False` | `import` | Pure in-memory validation; zero staging writes |
| `--force` | `bool` | `False` | `import` | Replace the entire target. Inputs must stay outside it. Keep output separate from the template tree. |
| `--max-source-mb` | `float` | `200.0` | `preview`, `import` | Hard upper limit for single source file |
| `--max-project-mb` | `float` | `500.0` | `preview`, `import` | Hard upper limit for total project inputs |
| `--max-chapters` | `int` | `20000` | `preview`, `import` | Hard upper limit for exported chapter count |
| `--memory-limit-mb` | `int` | `1024` | all | Process memory budget ceiling (MB) |
| `--large-file-policy` | `warn \| block \| allow` | `warn` | `preview`, `import` | Policy on soft capacity warnings (20 MB src / 100 MB proj) |
| `--strict-warnings` | `bool` | `False` | all | Exit with code `10` when actionable warnings exist |

## 3. Standardized Exit Codes

| Code | Constant | Meaning |
| :---: | :--- | :--- |
| `0` | `EXIT_OK` | Success |
| `1` | `EXIT_INTERNAL_ERROR` | Unexpected internal error or user abort |
| `2` | `EXIT_USAGE_OR_CONFIG_ERROR` | Bad CLI flag, missing file, invalid rules/corrections, or hash/snippet drift |
| `3` | `EXIT_ENCODING_BLOCKED` | Ambiguous/low-confidence encoding or strict decode byte error |
| `4` | `EXIT_CAPACITY_BLOCKED` | Hard limit exceeded or `--large-file-policy block` hit |
| `5` | `EXIT_INTEGRITY_FAILED` | Conservation failure, readback mismatch, missing or tampered evidence |
| `6` | `EXIT_TARGET_CONFLICT_OR_LOCKED` | Input/output overlap (also checked on dry run), existing target without `--force`, file lock, protected writing workspace or unresolved journal |
| `10` | `EXIT_OK_WITH_WARNINGS` | Success with actionable warnings under `--strict-warnings` |

## 4. Typical Troubleshooting Flow

- **Exit Code `3` (Encoding Blocked)**: Run again with explicit `--encoding gb18030` or `--encoding utf-8`. If a specific byte offset is reported, inspect that byte sequence—the file likely contains mixed encodings or historical corruption.
- **Exit Code `6` (OUTPUT_OVERLAPS_INPUT)**: Choose a separate report or project path. `--force` cannot override this check. Existing unrelated reports are replaced.
- **Exit Code `6` (Target Locked on Windows)**: Close editors, VS Code tabs, Explorer preview panes, or terminals holding files inside the target directory, then inspect the journal and target before retrying.
- **External `--template-dir` Compliance Note**: `aj-novel-importer` itself is MIT-licensed and ships zero third-party prompt templates. When you locally mount external templates via `--template-dir`, licensing and redistribution terms for those generated files remain governed by the license of the templates you supplied.

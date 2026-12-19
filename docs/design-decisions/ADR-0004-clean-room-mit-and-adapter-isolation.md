# ADR-0004: Clean-Room MIT Core and Pluggable Adapter Isolation

- **Status**: Accepted
- **Date**: 2026-12-19

## Context
Downstream novel-writing workflows may ship prompts and Markdown templates under restrictive licenses (such as `CC BY-NC 4.0`). Embedding those assets directly inside `aj-novel-importer` would taint repository licensing, block commercial-friendly MIT reuse, and couple a general-purpose text ETL engine to a single vertical workflow.

## Decision
1. Build `aj-novel-importer` **100% Clean-Room from scratch under the MIT License**.
2. Separate the **core import layer** (`正文/`, `project_materials/`, `import_manifest.json`, `import_report.md`) from the **project adapter layer** (`adapters/generic.py` vs `adapters/aj_novel.py`).
3. Ship only minimal original MIT placeholder files in `adapters/aj_novel.py` (`待确认/PLACEHOLDER.md`, `审读/PLACEHOLDER.md`, `workspace_meta.json`).
4. Provide an optional runtime `--template-dir` flag allowing users to mount external local templates without copying them into this repository, while strictly blocking any template path that collides with immutable evidence or manifest files.

## Rejected Alternatives
- **Bundling third-party workflow templates**: Violates Clean-Room MIT purity and limits applicability to non-novel ETL pipelines.
- **Single hardcoded output layout**: Forces generic RAG/knowledge-base users to receive irrelevant novel workspace directories.

## Consequences
- The repository remains 100% MIT-clean, independently publishable, and transferable to RAG / knowledge-base preprocessing.
- Users wishing to integrate downstream `CC BY-NC 4.0` workflows pass their local template directory at runtime via `--template-dir`.

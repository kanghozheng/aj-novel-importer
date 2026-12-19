# ADR-0002: Immutable Filesystem + JSON Manifest Over Embedded Database in 1.0

- **Status**: Accepted
- **Date**: 2026-12-19

## Context
Downstream consumers of `aj-novel-importer` include plain-Markdown local writing workflows, Git repositories, command-line scripts, and human authors directly inspecting chapters and outlines in text editors.

Introducing an embedded database (`SQLite` or `DuckDB`) in 1.0 would add binary storage opacity, weaken plain-text Git diffs, complicate human auditing, and enlarge the MVP dependency surface without a proven cross-book query requirement.

## Decision
Use an **immutable standardized directory layout** (`正文/` + `project_materials/`) paired with a strictly validated Pydantic v2 **`import_manifest.json`** ledger as the 1.0 source of truth. To handle 10,000+ small chapter files on NTFS, automatically switch from `flat` to `volume_partitioned` or `bucket_partitioned` (500 files per subdirectory).

## Rejected Alternatives
- **SQLite / DuckDB as primary store in 1.0**: Deferred to 1.1+ as an optional read-only secondary index for multi-book corpus search.
- **Vector database / RAG store**: Out of scope for a deterministic zero-LLM ETL initialization engine.

## Consequences
- Human-readable, Git-friendly, editor-friendly outputs with zero DB lock or schema-migration tooling needed.
- Offline integrity checks (`aj-novel-import check`) verify file hashes directly against `import_manifest.json`.
- For extreme scales (> 20,000 chapters), future versions can shard `chapters` into per-volume manifest index files or add an optional DuckDB read replica.

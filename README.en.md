# AJ Novel Importer

[简体中文](README.zh-CN.md) · Python 3.11+ · [MIT](LICENSE)

Split long Chinese manuscripts into chapter files, keep outlines separate, and verify the export against a manifest. The CLI runs locally without an LLM or database.

## Verified development snapshot

[Windows run](engineering/validation/final.txt) with 102 tests passed, one symlink privilege skip and 91.66% coverage of the importer package. The 500K smoke check ran separately. [Crash and revision tests](tests/integration/test_synthetic.py) stop a real child process and compare five original chapters with a six-chapter revision. The optional [writing skill](https://github.com/kanghozheng/aj-novel-skill) has a separate license and test suite. Narrative state extraction and semantic merges remain outside this CLI.

## Try the sample

The [sample manuscript](examples/sample-novel/sample_novel.txt) restarts chapter numbering in volume two. Line 8 contains “第一章” inside dialogue. The importer keeps the sentence in its chapter and flags it for review in the [audit report](examples/sample-manifest/import_report.md).

From the repository root in an active virtual environment, choose a new output directory.

```shell
python -m pip install -e ".[dev]"
aj-novel-import preview --source examples/sample-novel/sample_novel.txt
aj-novel-import import --source examples/sample-novel/sample_novel.txt --output ./my_project --materials examples/sample-outline/outline.md --materials examples/sample-outline/worldbuilding.yaml --material-type outline.md=outline --material-type worldbuilding.yaml=worldbuilding --outline-status complete
aj-novel-import check ./my_project
```

The check should report `verified_chapters=5 verified_materials=2 recovery_warnings=0`. The five files include front matter and four numbered exports.

```text
my_project/
├── 正文/
│   ├── 0000_front_matter.md
│   ├── vol_001_第一卷_朔风初起/
│   └── vol_002_第二卷_沧浪问道/
├── project_materials/
├── 待确认/
├── 审读/
├── import_manifest.json
├── import_report.md
└── workspace_meta.json
```

Use `--profile generic` for plain-text chapters. The `--force` option replaces the whole target directory. Keep source files and templates outside it. [CLI reference and exit codes](docs/cli-reference.md)

## How a manuscript becomes a project

```mermaid
flowchart LR
    A["Source text"] --> B["Detect encoding"]
    B --> C["Scan chapter boundaries"]
    C --> D["Export byte ranges"]
    E["Outline and notes"] --> F["Stage separate files"]
    D --> F
    F --> G{"Verify hashes"}
    G -->|Pass| H["Publish directory"]
    G -->|Fail| I["Discard staging"]
```

- **Provenance.** Two streaming passes track original byte ranges and verify non-whitespace content across the export. [Data contracts](docs/data-contracts.md)
- **Recovery.** Input overlap checks run before staging. Replacement uses a retained backup and journal to recover from a failed directory switch. [Fault-injection tests](tests/integration/test_recovery.py)
- **Revision matching.** The [Python service](src/aj_novel_importer/services/incremental.py) compares hashes, titles and character trigrams to identify renumbered chapters and flag ambiguous matches. [200-chapter test](tests/integration/test_incremental.py)

## Three-Branch Data Governance (Separation of Powers)

| Layer | Directory | Access | Meaning |
| :--- | :--- | :--- | :--- |
| **Immutable Evidence** | `正文/` | Read-only (audited by `check`) | Occurred narrative facts (`.md` in `aj-novel`, `.txt` in `generic`, verbatim raw text) |
| **Author Intent** | `project_materials/` | Read-only copies + SHA-256 dedup | Author outlines, worldbuilding, character sheets (heuristics never promoted as facts) |
| **Derived Workspace** | `待确认/`, `审读/` *(optional `aj-novel` profile)* | Mutable by downstream tools | Pending AI/human drafts and audit notes—never allowed to mutate evidence |

---

## Historical synthetic import benchmark

Measured on Windows with Python 3.11.7 and `tracemalloc` enabled. Each corpus had one excluded warmup. FP and FN are summed over all measured rounds.

![Mean import time and peak memory across five synthetic inputs](docs/benchmark.svg)

| Corpus | Chapters | N | Mean (s) | P95 (s) | Max RSS (MiB) | FP / FN |
|---|---:|---:|---:|---:|---:|---:|
| 500K (UTF-8) | 167 | 5 | 4.673 | 4.786 | 39.45 | 0 / 0 |
| 1M (UTF-8) | 334 | 5 | 8.955 | 9.037 | 43.38 | 0 / 0 |
| 2M (UTF-8) | 667 | 5 | 18.775 | 20.137 | 53.52 | 0 / 0 |
| 2M (GB18030) | 667 | 5 | 20.240 | 20.582 | 53.89 | 0 / 0 |
| Stress-10K | 10,000 | 3 | 120.782 | 124.621 | 252.54 | 0 / 0 |

All 23 measured imports passed content conservation. The two fault-injection checks ran separately. Results cover deterministic synthetic inputs only. Small samples limit interpretation of P95.

[Full results](engineering/benchmark-results.md) · [Raw rounds and ground truth](engineering/benchmarks/2026-12-20-v2.json) · [Reproduction steps](engineering/benchmark-methodology.md)

---

## Documentation & Engineering Records

- **Architecture & Contracts**:
  - [docs/architecture.md](docs/architecture.md) · [docs/data-contracts.md](docs/data-contracts.md) · [docs/cli-reference.md](docs/cli-reference.md)
  - ADRs: [ADR-0001](docs/design-decisions/ADR-0001-two-pass-binary-streaming.md) · [ADR-0002](docs/design-decisions/ADR-0002-filesystem-and-manifest-over-db.md) · [ADR-0003](docs/design-decisions/ADR-0003-multi-feature-incremental-matching.md) · [ADR-0004](docs/design-decisions/ADR-0004-clean-room-mit-and-adapter-isolation.md)
- **Engineering Verification Archive**:
  - [engineering/problem-discovery.md](engineering/problem-discovery.md) *(10 documented engineering cases linked to live tests)*
  - [engineering/engineering-log.md](engineering/engineering-log.md) · [engineering/trade-offs.md](engineering/trade-offs.md) · [engineering/known-limitations.md](engineering/known-limitations.md)
  - [engineering/benchmark-methodology.md](engineering/benchmark-methodology.md) · [engineering/benchmark-results.md](engineering/benchmark-results.md)
- **Runnable Examples**:
  - [examples/sample-novel/](examples/sample-novel/) · [examples/sample-outline/](examples/sample-outline/) · [examples/sample-manifest/](examples/sample-manifest/) *(generated directly by `aj-novel-import`)*

---

## License

[MIT](LICENSE). External templates are optional and supplied by the user. [Changelog](CHANGELOG.md)

## Recovery in the local development build

Import each revision into a fresh directory and compare chapters after `check`. Keep creative work separate. The importer does not infer narrative state or merge edits. The companion AJ index needs a fresh sync after upgrading to recognize both Markdown and generic TXT chapters.

`--force` retains the previous tree in a sibling `.aj_backup_*`. A root `01-项目状态.md` or non-placeholder files under `待确认/` or `审读/` block replacement with exit 6. Other custom files may remain only in the backup.

Stop all writers before running `python -m aj_novel_importer recover ./my_book` followed by `python -m aj_novel_importer check ./my_book`. Recovery needs one matching journal. It verifies an existing target or validates and restores the backup if the target is missing. Success archives the journal as `.resolved` and leaves staging for review. On failure preserve all artifacts for manual inspection.

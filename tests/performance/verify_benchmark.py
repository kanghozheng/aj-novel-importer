"""Rebuild synthetic inputs and check recorded measurements without timing another import."""

from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from tests.performance import benchmark_suite as suite


def verify_row(row: dict[str, Any], spec: suite.CorpusSpec, folder: Path) -> None:
    if row["spec"] != asdict(spec) or row["name"] != spec.name:
        raise ValueError(f"Incorrect spec: {spec.name}")
    source, truth = suite.generate_synthetic_corpus(spec, folder)
    gt = json.loads(truth.read_text(encoding="utf-8"))
    if gt != row["ground_truth"] or hashlib.sha256(source.read_bytes()).hexdigest() != gt["sha256"]:
        raise ValueError(f"Corpus or boundary mismatch: {spec.name}")
    samples = row["samples"]
    phases = ["warmup"] * spec.warmup + ["measured"] * spec.runs
    if [r["phase"] for r in samples] != phases:
        raise ValueError(f"Missing or misclassified rounds: {spec.name}")
    for idx, r in enumerate(samples):
        if (
            r["index"] != idx
            or r["elapsed_ns"] <= 0
            or r["elapsed_s"] != r["elapsed_ns"] / 1e9
            or r["peak_tracemalloc_mb"] != round(r["peak_tracemalloc_bytes"] / 2**20, 3)
            or r["false_splits"] != len(r["false_lines"])
            or r["missed_splits"] != len(r["missed_lines"])
        ):
            raise ValueError(f"Inconsistent sample: {spec.name} #{idx}")
        if (
            r["false_splits"]
            or r["missed_splits"]
            or not r["conservation_ok"]
            or r["selected_encoding"] != spec.encoding
            or r["storage_layout"] != spec.expected_layout
        ):
            raise ValueError(f"Quality gate failed: {spec.name} #{idx}")
    if suite.summarize(samples, spec.chapter_count) != row["summary"]:
        raise ValueError(f"Summary mismatch: {spec.name}")


def verify(payload: dict[str, Any], *, check_code: bool = False) -> None:
    if payload["schema"] != 2 or not payload.get("finished_utc"):
        raise ValueError("Expected a completed schema 2 run")
    if payload["rollback"] != {"staging_os_error": True, "commit_permission_error": True}:
        raise ValueError("Missing or failed rollback cases")
    if check_code:
        env = payload["environment"]
        runner = hashlib.sha256(Path(suite.__file__).read_bytes()).hexdigest()
        if env["runner_sha256"] != runner or env["source_sha256"] != suite.source_digest():
            raise ValueError("Runner or source bytes changed (check line endings)")
    specs = {spec.name: spec for spec in suite.CORPUS_SPECS}
    rows = payload["results"]
    if [r["name"] for r in rows] != list(specs):
        raise ValueError("Expected the complete five-corpus suite")
    with tempfile.TemporaryDirectory() as td:
        for row in rows:
            verify_row(row, specs[row["name"]], Path(td))
    paired = {r["ground_truth"]["text_sha256"] for r in rows if r["name"].startswith("Corpus-2M")}
    if len(paired) != 1:
        raise ValueError("Encoding comparison requires identical Unicode text")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--check-code", action="store_true", help="Require exact source bytes.")
    args = parser.parse_args()
    payload = json.loads(args.path.read_text(encoding="utf-8"))
    verify(payload, check_code=args.check_code)
    for row in payload["results"]:
        print(row["name"], json.dumps(row["summary"], sort_keys=True))
    print("Verified all five corpora, round counts, summaries and recorded quality gates.")


if __name__ == "__main__":
    main()

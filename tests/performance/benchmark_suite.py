"""Deterministic benchmark suite for aj-novel-importer (SEED = 20260101).

Generates five synthetic corpora with ground-truth split boundaries and measures:
- Cold-start subprocess wall-clock time (Mean / P50 / P95 / StdDev)
- Peak RSS working set memory (MB) & Python ``tracemalloc`` heap peak (MB)
- False Split Rate & Missed Split Rate & low-confidence candidate count
- Segment ownership ledger conservation pass rate (target: 100%)
- Fault-injection rollback recovery pass rate (target: 100%)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

BENCHMARK_SEED = 20260101

_COMMON_CJK_POOL = (
    "天地玄黄宇宙洪荒日月盈昃辰宿列张寒来暑往秋收冬藏闰余成岁律吕调阳"
    "云腾致雨露结为霜金生丽水玉出昆冈剑号巨阙珠称夜光果珍李柰菜重芥姜"
    "海咸河淡鳞潜羽翔龙师火帝鸟官人皇始制文字乃服衣裳推位让国有虞陶唐"
    "吊民伐罪周发殷汤坐朝问道垂拱平章爱育黎首臣伏戎羌遐迩一体率宾归王"
    "鸣凤在竹白驹食场化被草木赖及万方盖此身发四大五常恭惟鞠养岂敢毁伤"
    "女慕贞洁男效才良知过必改得能莫忘罔谈彼短靡恃己长信使可覆器欲难量"
    "山风吹过青石古道松涛阵阵少年收起残剑转身望向远方城池灯火通明夜色渐深"
    "江湖路远唯有一诺千金不可轻弃春水初生秋林落叶寒梅映雪孤舟横渡沧海云帆"
)


@dataclass(frozen=True, slots=True)
class CorpusSpec:
    name: str
    target_cjk_chars: int
    chapter_count: int
    volume_count: int
    encoding: str
    include_toc: bool
    toc_entries: int = 0
    expected_layout: str = "volume_partitioned"
    runs: int = 5
    warmup: int = 1


CORPUS_SPECS: tuple[CorpusSpec, ...] = (
    CorpusSpec(
        name="Corpus-500K (UTF-8)",
        target_cjk_chars=500_000,
        chapter_count=167,
        volume_count=2,
        encoding="utf-8",
        include_toc=False,
        expected_layout="volume_partitioned",
        runs=5,
        warmup=1,
    ),
    CorpusSpec(
        name="Corpus-1M (UTF-8)",
        target_cjk_chars=1_000_000,
        chapter_count=334,
        volume_count=4,
        encoding="utf-8",
        include_toc=False,
        expected_layout="volume_partitioned",
        runs=5,
        warmup=1,
    ),
    CorpusSpec(
        name="Corpus-2M (UTF-8)",
        target_cjk_chars=2_000_000,
        chapter_count=667,
        volume_count=8,
        encoding="utf-8",
        include_toc=True,
        toc_entries=200,
        expected_layout="volume_partitioned",
        runs=5,
        warmup=1,
    ),
    CorpusSpec(
        name="Corpus-2M (GB18030)",
        target_cjk_chars=2_000_000,
        chapter_count=667,
        volume_count=8,
        encoding="gb18030",
        include_toc=True,
        toc_entries=200,
        expected_layout="volume_partitioned",
        runs=5,
        warmup=1,
    ),
    CorpusSpec(
        name="Corpus-Stress-10K",
        target_cjk_chars=2_000_000,
        chapter_count=10_000,
        volume_count=0,
        encoding="utf-8",
        include_toc=False,
        expected_layout="bucket_partitioned",
        runs=3,
        warmup=1,
    ),
)


def _make_paragraph(rng: random.Random, approx_chars: int) -> str:
    pool_len = len(_COMMON_CJK_POOL)
    out: list[str] = []
    remaining = approx_chars
    while remaining > 0:
        sent_len = min(remaining, rng.randint(18, 42))
        start = rng.randrange(pool_len)
        step = rng.choice((1, 2, 3, 5))
        chunk = "".join(_COMMON_CJK_POOL[(start + k * step) % pool_len] for k in range(sent_len))
        out.append(chunk + rng.choice(("。", "。", "。", "！", "？")))
        remaining -= sent_len
    return "".join(out)


def generate_synthetic_corpus(spec: CorpusSpec, out_dir: Path) -> tuple[Path, Path]:
    """Generate a deterministic corpus file and matching ``ground_truth.json``."""
    rng = random.Random(BENCHMARK_SEED)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_name = (
        spec.name.lower().replace(" ", "_").replace("(", "").replace(")", "").replace("-", "_")
    )
    novel_path = out_dir / f"{safe_name}.txt"
    gt_path = out_dir / f"{safe_name}_ground_truth.json"

    chars_per_chap = max(120, spec.target_cjk_chars // spec.chapter_count)
    fullwidth_digits = str.maketrans("0123456789", "０１２３４５６７８９")

    raw_lines: list[str] = [
        "《基准测试合成长篇》",
        "本文件由确定性种子自动生成，仅用于性能压测。",
        "",
    ]

    if spec.include_toc and spec.toc_entries > 0:
        raw_lines.append("全书目录")
        for t_idx in range(1, spec.toc_entries + 1):
            raw_lines.append(f"第{t_idx}章 合成章节标题{t_idx}")
        raw_lines.append("")

    true_chapter_lines: list[int] = []
    false_positive_lines: list[int] = []
    volume_lines: list[int] = []

    if spec.volume_count > 0:
        base_per_vol = spec.chapter_count // spec.volume_count
        rem = spec.chapter_count % spec.volume_count
        vol_sizes = [base_per_vol + (1 if v < rem else 0) for v in range(spec.volume_count)]
    else:
        vol_sizes = [spec.chapter_count]

    global_ch = 0
    for v_idx, v_ch_count in enumerate(vol_sizes, start=1):
        if spec.volume_count > 0:
            raw_lines.append(f"第{v_idx}卷 测试分卷{v_idx}")
            volume_lines.append(len(raw_lines))
            raw_lines.append("")

        for local_ch in range(1, v_ch_count + 1):
            global_ch += 1
            # Every 10th chapter uses an irregular heading (fullwidth digits + wide spaces)
            if global_ch % 10 == 0:
                fw_num = str(local_ch).translate(fullwidth_digits)
                heading = f"第{fw_num}章　　异形标题{global_ch}"
            else:
                heading = f"第{local_ch}章 合成章节标题{global_ch}"
            raw_lines.append(heading)
            true_chapter_lines.append(len(raw_lines))

            # Build paragraphs totaling chars_per_chap
            para_size = max(60, chars_per_chap // 3)
            raw_lines.append(_make_paragraph(rng, para_size))
            # Every 5th chapter injects 1 dialogue pseudo-heading negative sample
            if global_ch % 5 == 0 and chars_per_chap >= 160:
                raw_lines.append(f"“第{local_ch}章的口诀你记住了吗？”长老问道。")
                false_positive_lines.append(len(raw_lines))
            raw_lines.append(_make_paragraph(rng, para_size))
            raw_lines.append(_make_paragraph(rng, chars_per_chap - para_size * 2))
            raw_lines.append("")

    full_text = "\n".join(raw_lines) + "\n"
    encoded = full_text.encode(spec.encoding)
    novel_path.write_bytes(encoded)

    gt_payload = {
        "name": spec.name,
        "seed": BENCHMARK_SEED,
        "encoding": spec.encoding,
        "byte_size": len(encoded),
        "sha256": hashlib.sha256(encoded).hexdigest(),
        "text_sha256": hashlib.sha256(full_text.encode("utf-8")).hexdigest(),
        "total_lines": len(raw_lines),
        "expected_volume_count": len(volume_lines),
        "expected_chapter_count": len(true_chapter_lines),
        "expected_chapter_lines": true_chapter_lines,
        "injected_false_positive_lines": false_positive_lines,
        "toc_entries": spec.toc_entries if spec.include_toc else 0,
        "expected_layout": spec.expected_layout,
    }
    gt_path.write_text(json.dumps(gt_payload, indent=2), encoding="utf-8", newline="\n")
    return (novel_path, gt_path)


def _run_single_cold_subprocess(
    novel_path: Path,
    gt_path: Path,
    out_dir: Path,
    encoding: str,
) -> dict[str, Any]:
    """Execute one isolated cold-start import + tracemalloc + accuracy check."""
    worker_code = """
import json, pathlib, sys, time, tracemalloc
from aj_novel_importer.analysis.capacity import sample_memory_usage_mb
from aj_novel_importer.config import ImportConfig
from aj_novel_importer.services import import_project

src = pathlib.Path(sys.argv[1])
gt_file = pathlib.Path(sys.argv[2])
out_dir = pathlib.Path(sys.argv[3])
encoding_arg = sys.argv[4]

gt = json.loads(gt_file.read_text(encoding="utf-8"))
tracemalloc.start()
t0 = time.perf_counter_ns()
res = import_project(ImportConfig(
    source_path=src,
    output_dir=out_dir,
    profile="aj-novel",
    encoding=encoding_arg,
))
elapsed = time.perf_counter_ns() - t0
_, peak_traced_bytes = tracemalloc.get_traced_memory()
tracemalloc.stop()
peak_rss, _ = sample_memory_usage_mb()

mf = res.manifest
pred_lines = {c.line_start for c in mf.chapters if c.section_kind != "front_matter"}
true_lines = set(gt["expected_chapter_lines"])
false_splits = len(pred_lines - true_lines)
missed_splits = len(true_lines - pred_lines)
conservation_ok = bool(
    mf.integrity_report is not None
    and mf.integrity_report.byte_coverage_complete
    and mf.integrity_report.content_conservation_verified
    and mf.integrity_report.unassigned_gap_bytes == 0
)

print(json.dumps({
    "elapsed_ns": elapsed,
    "elapsed_s": elapsed / 1e9,
    "peak_tracemalloc_bytes": peak_traced_bytes,
    "false_lines": sorted(pred_lines - true_lines),
    "missed_lines": sorted(true_lines - pred_lines),
    "peak_rss_mb": peak_rss,
    "peak_tracemalloc_mb": round(peak_traced_bytes / (1024 * 1024), 3),
    "total_cjk_chars": mf.capacity_report.total_cjk_chars,
    "total_raw_chars": mf.capacity_report.total_raw_chars,
    "exported_chapters": len(mf.chapters),
    "detected_formal_chapters": len(pred_lines),
    "false_splits": false_splits,
    "missed_splits": missed_splits,
    "low_confidence_candidates": len(mf.low_confidence_candidates),
    "storage_layout": mf.capacity_report.storage_layout,
    "conservation_ok": conservation_ok,
    "selected_encoding": mf.source_metadata.selected_encoding if mf.source_metadata else None,
    "encoding_confidence": mf.source_metadata.encoding_confidence if mf.source_metadata else None,
}))
"""
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            worker_code,
            str(novel_path),
            str(gt_path),
            str(out_dir),
            encoding,
        ],
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])  # type: ignore[no-any-return]


def verify_rollback() -> dict[str, bool]:
    """Run fault-injection rollback check inside a clean temp directory."""
    from aj_novel_importer.services import StagingTransaction

    ok1 = ok2 = False
    with tempfile.TemporaryDirectory() as td:
        target = Path(td) / "rollback_target"
        target.mkdir()
        (target / "keep.txt").write_text("immutable-v1", encoding="utf-8")
        orig_sha = hashlib.sha256((target / "keep.txt").read_bytes()).hexdigest()

        # Case 1: mid-staging OSError
        try:
            with StagingTransaction(target, force=True, retry_delays=(0.001,)) as tx:
                (tx.staging_dir / "partial.txt").write_text("dirty", encoding="utf-8")
                raise OSError("injected staging failure")
        except OSError:
            ok1 = (
                not list(Path(td).glob(".aj_*"))
                and hashlib.sha256((target / "keep.txt").read_bytes()).hexdigest() == orig_sha
            )

        # Case 2: commit rename failure after backup step
        calls = 0

        def _fail_second(src: Path, dst: Path) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                src.replace(dst)
                return
            raise PermissionError("injected commit lock")

        try:
            with StagingTransaction(
                target,
                force=True,
                retry_delays=(0.001,),
                rename_fn=_fail_second,
            ) as tx:
                (tx.staging_dir / "new.txt").write_text("v2", encoding="utf-8")
                tx.commit()
        except PermissionError:
            ok2 = (
                not list(Path(td).glob(".aj_*"))
                and hashlib.sha256((target / "keep.txt").read_bytes()).hexdigest() == orig_sha
            )

    return {"staging_os_error": ok1, "commit_permission_error": ok2}


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    low = int(rank)
    high = min(low + 1, len(sorted_vals) - 1)
    weight = rank - low
    return sorted_vals[low] * (1.0 - weight) + sorted_vals[high] * weight


def collect_environment_info() -> dict[str, Any]:
    """Capture non-identifying hardware/runtime metadata for reproducible benchmark logs."""
    ram_gb: float | None = None
    if sys.platform == "win32":
        try:
            import ctypes

            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemStatus()
            stat.dwLength = ctypes.sizeof(_MemStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                ram_gb = round(stat.ullTotalPhys / (1024**3), 1)
        except Exception:
            ram_gb = None

    return {
        "os": platform.platform(),
        "python": platform.python_version(),
        "machine": platform.machine(),
        "cpu_count_logical": os.cpu_count(),
        "ram_gb": ram_gb,
        "seed": BENCHMARK_SEED,
        "temp_dir_kind": "system_temp",
        "packages": {k: version(k) for k in ("pydantic", "pydantic-core", "PyYAML", "typer-slim")},
        "source_sha256": source_digest(),
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }


def source_digest() -> str:
    root = Path(__file__).resolve().parents[2] / "src"
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py"), key=lambda f: f.relative_to(root).as_posix()):
        digest.update(path.relative_to(root).as_posix().encode() + bytes(1))
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def summarize(samples: list[dict[str, Any]], expected: int) -> dict[str, Any]:
    """Pool counts across measured rounds; no rounding before aggregation."""
    runs = [s for s in samples if s["phase"] == "measured"]
    if not runs or expected <= 0:
        raise ValueError("Need measured rounds and positive ground truth")
    times = sorted(s["elapsed_ns"] / 1e9 for s in runs)
    rss = [s["peak_rss_mb"] for s in runs if s["peak_rss_mb"] is not None]
    predicted = sum(s["detected_formal_chapters"] for s in runs)
    fp = sum(s["false_splits"] for s in runs)
    fn = sum(s["missed_splits"] for s in runs)
    actual = expected * len(runs)
    if any(
        s["detected_formal_chapters"] - s["false_splits"] != expected - s["missed_splits"]
        for s in runs
    ):
        raise ValueError("Inconsistent boundary counts")
    return {
        "runs_measured": len(runs),
        "elapsed_mean_s": statistics.mean(times),
        "elapsed_p50_s": _percentile(times, 50),
        "elapsed_p95_s": _percentile(times, 95),
        "elapsed_stddev_s": statistics.stdev(times) if len(times) > 1 else None,
        "peak_rss_max_mb": max(rss) if rss else None,
        "rss_samples": len(rss),
        "peak_tracemalloc_max_mb": max(s["peak_tracemalloc_bytes"] for s in runs) / 2**20,
        "predicted_total": predicted,
        "expected_total": actual,
        "false_splits": fp,
        "missed_splits": fn,
        "false_discovery_pct": 100 * fp / predicted if predicted else None,
        "missed_split_pct": 100 * fn / actual,
        "conservation_passes": sum(s["conservation_ok"] for s in runs),
    }


def run_benchmark_suite(
    specs: tuple[CorpusSpec, ...] = CORPUS_SPECS,
    *,
    output_json: Path | None = None,
) -> dict[str, Any]:
    """Keep warmups and checkpoint each completed round to a new JSON file."""
    if output_json is not None:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.touch(exist_ok=False)
    results: list[dict[str, Any]] = []
    payload = {
        "schema": 2,
        "started_utc": datetime.now(UTC).isoformat(),
        "environment": collect_environment_info(),
        "rollback": verify_rollback(),
        "results": results,
    }

    def checkpoint() -> None:
        if output_json is not None:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=output_json.parent, delete=False
            ) as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
                f.write("\n")
            Path(f.name).replace(output_json)

    checkpoint()
    with tempfile.TemporaryDirectory(prefix="aj_bench_") as td:
        work = Path(td)
        for spec in specs:
            src, truth = generate_synthetic_corpus(spec, work / "corpora")
            gt = json.loads(truth.read_text(encoding="utf-8"))
            samples: list[dict[str, Any]] = []
            row: dict[str, Any] = {
                "name": spec.name,
                "spec": asdict(spec),
                "ground_truth": gt,
                "samples": samples,
            }
            results.append(row)
            for idx in range(spec.warmup + spec.runs):
                phase = "warmup" if idx < spec.warmup else "measured"
                sample = _run_single_cold_subprocess(src, truth, work / f"{src.stem}_{idx}", "auto")
                sample.update(phase=phase, index=idx, finished_utc=datetime.now(UTC).isoformat())
                samples.append(sample)
                checkpoint()
                print(f"{spec.name} {phase} #{idx}: {sample['elapsed_s']:.3f}s", flush=True)
            row["summary"] = summarize(samples, gt["expected_chapter_count"])
            checkpoint()
    payload["finished_utc"] = datetime.now(UTC).isoformat()
    checkpoint()
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Run reproducible aj-novel-importer benchmarks.")
    parser.add_argument("--out-json", type=Path, default=None, help="Save raw JSON results.")
    parser.add_argument(
        "--only",
        type=str,
        default=None,
        help="Optional substring filter on corpus name.",
    )
    args = parser.parse_args()
    selected = (
        tuple(s for s in CORPUS_SPECS if args.only.lower() in s.name.lower())
        if args.only
        else CORPUS_SPECS
    )
    if not selected:
        raise SystemExit(f"No corpus matched --only={args.only!r}")
    payload = run_benchmark_suite(selected, output_json=args.out_json)
    if args.out_json is None:
        print(json.dumps(payload, ensure_ascii=False))
    if not all(payload["rollback"].values()) or any(
        not r["conservation_ok"]
        or r["false_splits"]
        or r["missed_splits"]
        or r["storage_layout"] != row["spec"]["expected_layout"]
        or r["selected_encoding"] != row["spec"]["encoding"]
        for row in payload["results"]
        for r in row["samples"]
    ):
        raise SystemExit("Benchmark validation failed; inspect raw samples.")


if __name__ == "__main__":
    main()

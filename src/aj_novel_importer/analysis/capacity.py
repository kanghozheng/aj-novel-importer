"""Three-tier capacity management, directory partitioning, and memory telemetry (stdlib-only)."""

from __future__ import annotations

import ctypes
import sys
import tracemalloc
from dataclasses import dataclass
from typing import Final, Literal

from aj_novel_importer.config import LargeFilePolicyKind, StorageLayoutPreferenceKind
from aj_novel_importer.core.numbering import StorageLayoutKind
from aj_novel_importer.exceptions import CapacityBlockedError

BYTES_PER_MB: Final[int] = 1_024 * 1_024
CapacityTierKind = Literal["normal", "soft_warning", "hard_blocked"]


@dataclass(frozen=True, slots=True)
class CapacityEvaluation:
    """Three-tier capacity evaluation summary and chosen physical directory layout."""

    total_source_bytes: int
    total_project_bytes: int
    total_raw_chars: int
    total_non_ws_chars: int
    total_cjk_chars: int
    total_chapters: int
    storage_layout: StorageLayoutKind
    capacity_tier: CapacityTierKind
    triggered_thresholds: tuple[str, ...]
    peak_rss_mb: float | None = None
    peak_tracemalloc_mb: float | None = None


def decide_storage_layout(
    *,
    preference: StorageLayoutPreferenceKind,
    has_volumes: bool,
    total_chapters: int,
    bucket_partition_threshold: int = 1_000,
) -> StorageLayoutKind:
    """Determine physical directory layout to prevent 10K-file flat directory degradation."""
    if preference == "flat":
        return "flat"
    if preference == "volume_partitioned":
        return "volume_partitioned"
    if preference == "bucket_partitioned":
        return "bucket_partitioned"

    if has_volumes:
        return "volume_partitioned"
    if total_chapters > bucket_partition_threshold:
        return "bucket_partitioned"
    return "flat"


def _read_windows_peak_working_set_mb() -> float | None:
    try:

        class _ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(_ProcessMemoryCounters)
        windll_obj = getattr(ctypes, "windll", None)
        if windll_obj is None:
            return None
        kernel32 = windll_obj.kernel32
        psapi = windll_obj.psapi
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_ulong,
        ]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        handle = kernel32.GetCurrentProcess()
        ok = psapi.GetProcessMemoryInfo(
            handle, ctypes.byref(counters), ctypes.sizeof(_ProcessMemoryCounters)
        )
        if not ok:
            return None
        return round(float(counters.PeakWorkingSetSize) / BYTES_PER_MB, 3)
    except Exception:
        return None


def _read_posix_peak_rss_mb(platform_name: str) -> float | None:
    try:
        import importlib

        resource_mod = importlib.import_module("resource")
        rusage_self = int(resource_mod.RUSAGE_SELF)
        usage = float(resource_mod.getrusage(rusage_self).ru_maxrss)
        divisor = float(BYTES_PER_MB) if platform_name == "darwin" else 1_024.0
        return round(usage / divisor, 3)
    except Exception:
        return None


def sample_memory_usage_mb() -> tuple[float | None, float | None]:
    """Return ``(peak_rss_mb, peak_tracemalloc_mb)`` using pure stdlib facilities."""
    platform_name = str(getattr(sys, "platform", ""))
    rss_mb = (
        _read_windows_peak_working_set_mb()
        if platform_name == "win32"
        else _read_posix_peak_rss_mb(platform_name)
    )
    traced_mb: float | None = None
    if tracemalloc.is_tracing():
        _, peak_bytes = tracemalloc.get_traced_memory()
        traced_mb = round(float(peak_bytes) / BYTES_PER_MB, 3)
    return (rss_mb, traced_mb)


def evaluate_capacity(
    *,
    total_source_bytes: int,
    total_materials_bytes: int = 0,
    total_raw_chars: int = 0,
    total_non_ws_chars: int = 0,
    total_cjk_chars: int = 0,
    total_chapters: int = 0,
    has_volumes: bool = False,
    soft_source_mb: float = 20.0,
    max_source_mb: float = 200.0,
    soft_project_mb: float = 100.0,
    max_project_mb: float = 500.0,
    soft_chapters: int = 5_000,
    max_chapters: int = 20_000,
    memory_limit_mb: int = 1_024,
    large_file_policy: LargeFilePolicyKind = "warn",
    storage_layout_preference: StorageLayoutPreferenceKind = "auto",
    bucket_partition_threshold: int = 1_000,
    observed_rss_mb: float | None = None,
    observed_tracemalloc_mb: float | None = None,
    enforce: bool = True,
) -> CapacityEvaluation:
    """Evaluate 3-tier capacity thresholds and enforce hard limits or block policies."""
    total_project_bytes = total_source_bytes + total_materials_bytes
    layout = decide_storage_layout(
        preference=storage_layout_preference,
        has_volumes=has_volumes,
        total_chapters=total_chapters,
        bucket_partition_threshold=bucket_partition_threshold,
    )

    hard_triggers: list[str] = []
    soft_triggers: list[str] = []

    max_source_bytes = int(max_source_mb * BYTES_PER_MB)
    soft_source_bytes = int(soft_source_mb * BYTES_PER_MB)
    max_project_bytes = int(max_project_mb * BYTES_PER_MB)
    soft_project_bytes = int(soft_project_mb * BYTES_PER_MB)

    src_mb = total_source_bytes / BYTES_PER_MB
    proj_mb = total_project_bytes / BYTES_PER_MB

    if total_source_bytes > max_source_bytes:
        hard_triggers.append(f"MAX_SOURCE_MB_EXCEEDED ({src_mb:.2f} MB > {max_source_mb} MB)")
    elif total_source_bytes >= soft_source_bytes:
        soft_triggers.append(f"SOFT_SOURCE_MB_WARNING ({src_mb:.2f} MB >= {soft_source_mb} MB)")

    if total_project_bytes > max_project_bytes:
        hard_triggers.append(f"MAX_PROJECT_MB_EXCEEDED ({proj_mb:.2f} MB > {max_project_mb} MB)")
    elif total_project_bytes >= soft_project_bytes:
        soft_triggers.append(f"SOFT_PROJECT_MB_WARNING ({proj_mb:.2f} MB >= {soft_project_mb} MB)")

    if total_chapters > max_chapters:
        hard_triggers.append(f"MAX_CHAPTERS_EXCEEDED ({total_chapters} > {max_chapters})")
    elif total_chapters > soft_chapters:
        soft_triggers.append(f"SOFT_CHAPTERS_WARNING ({total_chapters} > {soft_chapters})")

    if observed_rss_mb is not None and observed_rss_mb > float(memory_limit_mb):
        hard_triggers.append(
            f"MEMORY_LIMIT_MB_EXCEEDED ({observed_rss_mb:.2f} MB > {memory_limit_mb} MB)"
        )

    all_triggers = (*hard_triggers, *soft_triggers)

    if hard_triggers or (soft_triggers and large_file_policy == "block"):
        tier: CapacityTierKind = "hard_blocked"
    elif soft_triggers and large_file_policy == "warn":
        tier = "soft_warning"
    else:
        tier = "normal"

    evaluation = CapacityEvaluation(
        total_source_bytes=total_source_bytes,
        total_project_bytes=total_project_bytes,
        total_raw_chars=total_raw_chars,
        total_non_ws_chars=total_non_ws_chars,
        total_cjk_chars=total_cjk_chars,
        total_chapters=total_chapters,
        storage_layout=layout,
        capacity_tier=tier,
        triggered_thresholds=all_triggers,
        peak_rss_mb=observed_rss_mb,
        peak_tracemalloc_mb=observed_tracemalloc_mb,
    )

    if enforce and tier == "hard_blocked":
        reason_str = "; ".join(all_triggers)
        raise CapacityBlockedError(
            f"Capacity gate blocked operation (policy={large_file_policy}): {reason_str}",
            error_code="CAPACITY_LIMIT_BLOCKED",
            details={
                "policy": large_file_policy,
                "triggered_thresholds": list(all_triggers),
                "total_source_bytes": total_source_bytes,
                "total_project_bytes": total_project_bytes,
                "total_chapters": total_chapters,
            },
        )

    return evaluation


__all__ = [
    "BYTES_PER_MB",
    "CapacityEvaluation",
    "CapacityTierKind",
    "decide_storage_layout",
    "evaluate_capacity",
    "sample_memory_usage_mb",
]

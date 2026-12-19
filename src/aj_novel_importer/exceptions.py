"""Domain exceptions and standardized CLI exit codes."""

from __future__ import annotations

from enum import IntEnum
from typing import Final

# Standardized CLI exit code constants (Specification Section 6.2)
EXIT_OK: Final[int] = 0
EXIT_INTERNAL_ERROR: Final[int] = 1
EXIT_USAGE_OR_CONFIG_ERROR: Final[int] = 2
EXIT_ENCODING_BLOCKED: Final[int] = 3
EXIT_CAPACITY_BLOCKED: Final[int] = 4
EXIT_INTEGRITY_FAILED: Final[int] = 5
EXIT_TARGET_CONFLICT_OR_LOCKED: Final[int] = 6
EXIT_OK_WITH_WARNINGS: Final[int] = 10


class ExitCode(IntEnum):
    """Enumeration of standardized process exit codes."""

    OK = EXIT_OK
    INTERNAL_ERROR = EXIT_INTERNAL_ERROR
    USAGE_OR_CONFIG_ERROR = EXIT_USAGE_OR_CONFIG_ERROR
    ENCODING_BLOCKED = EXIT_ENCODING_BLOCKED
    CAPACITY_BLOCKED = EXIT_CAPACITY_BLOCKED
    INTEGRITY_FAILED = EXIT_INTEGRITY_FAILED
    TARGET_CONFLICT_OR_LOCKED = EXIT_TARGET_CONFLICT_OR_LOCKED
    OK_WITH_WARNINGS = EXIT_OK_WITH_WARNINGS


class ImporterError(Exception):
    """Base exception for all predictable domain errors in aj-novel-importer."""

    exit_code: int = EXIT_INTERNAL_ERROR
    error_code: str = "INTERNAL_ERROR"

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if error_code is not None:
            self.error_code = error_code
        self.details: dict[str, object] = {} if details is None else dict(details)


class UsageOrConfigError(ImporterError):
    """Raised on invalid CLI flags, missing input paths, or schema/config mismatches."""

    exit_code: int = EXIT_USAGE_OR_CONFIG_ERROR
    error_code: str = "USAGE_OR_CONFIG_ERROR"


class EncodingBlockedError(ImporterError):
    """Raised on encoding ambiguity, low confidence, or strict stream decode failure."""

    exit_code: int = EXIT_ENCODING_BLOCKED
    error_code: str = "ENCODING_BLOCKED"

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "ENCODING_BLOCKED",
        byte_offset: int | None = None,
        line_no: int | None = None,
        details: dict[str, object] | None = None,
    ) -> None:
        merged = {} if details is None else dict(details)
        if byte_offset is not None:
            merged["byte_offset"] = byte_offset
        if line_no is not None:
            merged["line_no"] = line_no
        super().__init__(message, error_code=error_code, details=merged)
        self.byte_offset = byte_offset
        self.line_no = line_no


class CapacityBlockedError(ImporterError):
    """Raised when input size, chapter count, or memory budget exceeds configured limits."""

    exit_code: int = EXIT_CAPACITY_BLOCKED
    error_code: str = "CAPACITY_BLOCKED"


class IntegrityFailedError(ImporterError):
    """Raised when segment ownership ledger or non-whitespace hash conservation fails."""

    exit_code: int = EXIT_INTEGRITY_FAILED
    error_code: str = "INTEGRITY_FAILED"


class TargetConflictOrLockedError(ImporterError):
    """Raised when target directory exists without --force or OS file locks block commit."""

    exit_code: int = EXIT_TARGET_CONFLICT_OR_LOCKED
    error_code: str = "TARGET_CONFLICT_OR_LOCKED"


__all__ = [
    "EXIT_CAPACITY_BLOCKED",
    "EXIT_ENCODING_BLOCKED",
    "EXIT_INTEGRITY_FAILED",
    "EXIT_INTERNAL_ERROR",
    "EXIT_OK",
    "EXIT_OK_WITH_WARNINGS",
    "EXIT_TARGET_CONFLICT_OR_LOCKED",
    "EXIT_USAGE_OR_CONFIG_ERROR",
    "CapacityBlockedError",
    "EncodingBlockedError",
    "ExitCode",
    "ImporterError",
    "IntegrityFailedError",
    "TargetConflictOrLockedError",
    "UsageOrConfigError",
]

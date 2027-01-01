"""Uniform error codes and the common exception type used by every layer.

The codes E001..E013 are the ones required by the project brief.  E014 and
E099 are documented extensions (see ERROR_CODES.md).
"""

from __future__ import annotations

from typing import Any

# code -> (message_key, default English message)
ERROR_DEFINITIONS: dict[str, tuple[str, str]] = {
    "E001": ("destination_unavailable", "Storage destination unavailable"),
    "E002": ("insufficient_space", "Insufficient storage space"),
    "E003": ("save_not_found", "Save not found"),
    "E004": ("game_running", "Game still running"),
    "E005": ("integrity_check_failed", "Integrity check failed"),
    "E006": ("backup_damaged", "Damaged backup"),
    "E007": ("user_profile_mismatch", "User profile mismatch"),
    "E008": ("config_invalid", "Invalid configuration"),
    "E009": ("medium_removed", "Drive removed"),
    "E010": ("service_unreachable", "Service unavailable"),
    "E011": ("operation_already_active", "Operation already active"),
    "E012": ("function_not_supported", "Unsupported feature"),
    "E013": ("access_denied", "Access denied"),
    # Extensions (documented in ERROR_CODES.md)
    "E014": ("operation_not_found", "Operation not found"),
    "E099": ("internal_error", "Internal error"),
}

# Extension codes; kept separately so documentation/tests can tell them apart.
EXTENSION_CODES = frozenset({"E014", "E099"})


class SaveGuardError(Exception):
    """An error that can be shown to the user through the GUI.

    ``message`` is a human-readable English text.  ``message_key`` is a stable
    English identifier a GUI can map to its own translations.  ``details`` is
    free-form JSON with additional context (never required for display).
    """

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        message_key: str | None = None,
        details: Any = None,
        http_status: int | None = None,
        retryable: bool = False,
    ) -> None:
        if code not in ERROR_DEFINITIONS:
            # Never allow an undefined code to escape: that would break the
            # GUI's error mapping.
            details = {"original_code": code, "original_message": message}
            code = "E099"
        key, default_message = ERROR_DEFINITIONS[code]
        self.code = code
        self.message_key = message_key or key
        self.message = message or default_message
        self.details = details
        self.http_status = http_status
        self.retryable = retryable
        super().__init__(f"{self.code} {self.message}")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "message_key": self.message_key,
        }
        if self.details is not None:
            out["details"] = self.details
        if self.retryable:
            out["retryable"] = True
        return out


class AdapterError(SaveGuardError):
    """An error raised by a console adapter (PS5Upload or mock).

    Adapters raise this with an already-classified SaveGuard code.
    """

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        message_key: str | None = None,
        details: Any = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(
            code,
            message,
            message_key=message_key,
            details=details,
            retryable=retryable,
        )


def classify_ps5upload_error(text: str, http_status: int | None = None) -> tuple[str, str]:
    """Map an error text from the PS5Upload engine to a SaveGuard error code.

    PS5Upload does not expose typed error codes, only messages.  The mapping
    therefore uses conservative keyword heuristics and always falls back to a
    generic code instead of pretending to know more than the text says.
    Returns ``(code, message_key)``.
    """
    t = (text or "").lower()

    def has(*needles: str) -> bool:
        return any(n in t for n in needles)

    if has("no space", "not enough space", "enospc", "disk is full", "insufficient space"):
        return "E002", "insufficient_space"
    if has("different user", "another user's", "user does not match", "profile mismatch", "not this user"):
        return "E007", "user_profile_mismatch"
    if has("still running", "is running", "close the game", "game must not", "while the game", "close it first", "running now"):
        return "E004", "game_running"
    if has("no such file", "not found", "enoent", "does not exist", "no save", "has no save"):
        # A missing save is more precise than a removed drive when the text
        # names a save; the caller may refine this with its own context.
        return "E003", "save_not_found"
    if has("not mounted", "unmounted", "removed", "enodev", "enxio", "no longer attached", "drive is gone"):
        return "E009", "medium_removed"
    if has("integrity", "checksum", "crc", "corrupt", "damaged", "not a valid zip", "invalid zip"):
        return "E005", "integrity_check_failed"
    if has("permission denied", "access denied", "eacces", "eperm", "not permitted", "forbidden"):
        return "E013", "access_denied"
    if http_status in (401, 403):
        return "E013", "access_denied"
    if http_status in (502, 503, 504):
        return "E001", "destination_unavailable"
    return "E099", "internal_error"

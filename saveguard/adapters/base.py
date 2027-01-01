"""Console adapter interface and the normalized data types.

The backup engine never talks to a console directly.  It only uses a
``ConsoleAdapter``.  Two implementations exist:

* ``saveguard.adapters.ps5upload.Ps5UploadAdapter`` – live console through the
  local PS5Upload engine HTTP API (tested target: PS5 FW 14.42, PS5Upload
  14.0.15).
* ``saveguard.adapters.mock.MockAdapter`` – fully simulated console for GUI
  development and tests.

Normalized adapter types (plain JSON-like dicts)
------------------------------------------------
App:      {title_id, name, platform, origin, image_backed, system,
           save_title_id, installed}
SaveEntry:{title_id, user_id (int), user_key ("user_xxxxxxxx"), path, size,
           mtime (unix seconds), kind ("ps5"|"ps4"), platform ("PS5"|"PS4")}
Volume:   {path, kind ("internal"|"ext"|"usb"|"other"), fs_type, total_bytes,
           free_bytes, writable, is_placeholder}
Activity: {current_title, titles: [ActivityEntry]}
ActivityEntry: {title_id, name, total_seconds, session_active, launches,
           last_launch_ts, last_seen_ts}
Health:   {connected, adapter, adapter_version, engine_version, console_name,
           firmware, address, error}
"""

from __future__ import annotations

import re
from typing import Any, Protocol, runtime_checkable

USER_KEY_RE = re.compile(r"^user_[0-9a-f]{8}$")


def user_key_from_ps5(ps5_user_id: int) -> str:
    """PS5 numerical user id (e.g. 459611846) -> stable local key 'user_1b651ec6'."""
    return f"user_{int(ps5_user_id) & 0xFFFFFFFF:08x}"


def ps5_id_from_user_key(user_key: str) -> int:
    if not USER_KEY_RE.match(user_key or ""):
        raise ValueError(f"invalid user key: {user_key!r}")
    return int(user_key[5:], 16)


def platform_from_title(title_id: str, kind: str | None = None) -> str:
    if kind == "ps4" or title_id.upper().startswith("CUSA"):
        return "PS4"
    return "PS5"


def default_save_path(title_id: str, user_key: str, platform: str) -> str:
    """Save folder the PS5 uses for a user and title (also used for a first restore)."""
    hex_id = user_key[5:] if USER_KEY_RE.match(user_key) else user_key
    if platform.upper() == "PS4":
        return f"/user/home/{hex_id}/savedata/{title_id}"
    return f"/user/home/{hex_id}/savedata_prospero/{title_id}"


def volume_kind(path: str) -> str:
    if path == "/data":
        return "internal"
    if path.startswith("/mnt/ext"):
        return "ext"
    if path.startswith("/mnt/usb"):
        return "usb"
    return "other"


def normalize_user_id(value: Any) -> str | None:
    """Accept 'user_1b651ec6' or a decimal/hex PS5 user id and return the key."""
    if isinstance(value, int) and not isinstance(value, bool):
        if 0 <= value <= 0xFFFFFFFF:
            return user_key_from_ps5(value)
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if USER_KEY_RE.match(text):
            return text
        if text.isdigit():
            num = int(text)
            if 0 <= num <= 0xFFFFFFFF:
                return user_key_from_ps5(num)
    return None


@runtime_checkable
class ConsoleAdapter(Protocol):
    """Interface every console adapter must implement."""

    mode: str  # "live" or "mock"

    def health(self) -> dict[str, Any]:
        ...

    def list_apps(self) -> list[dict[str, Any]]:
        ...

    def list_saves(self) -> list[dict[str, Any]]:
        ...

    def list_volumes(self) -> list[dict[str, Any]]:
        ...

    def get_activity(self) -> dict[str, Any]:
        ...

    def get_app_details(self, title_id: str) -> dict[str, Any] | None:
        ...

    def create_save_archive(self, save_title_id: str, ps5_user_id: int, progress_cb: Any) -> str:
        """Create a PS5Upload-compatible save backup zip on this computer.

        Returns the path of the archive.  The caller copies it and then calls
        ``release_archive``.
        """
        ...

    def release_archive(self, path: str) -> None:
        ...

    def restore_save_archive(self, save_title_id: str, save_path: str, ps5_user_id: int, zip_path: str) -> None:
        ...

    def upload_file(self, local_path: str, dest: str, progress_cb: Any) -> None:
        ...

    def console_mkdir(self, path: str) -> None:
        ...

    def console_delete(self, path: str) -> None:
        ...

    def console_hash_crc32(self, path: str) -> str:
        ...

    def console_stat(self, path: str) -> bool:
        ...

    def fetch_icon(self, title_id: str) -> tuple[bytes, str] | None:
        """Return ``(image_bytes, mime_type)`` or None when no icon exists."""
        ...

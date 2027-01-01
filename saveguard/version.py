"""Version constants for PS5 SaveGuard.

The version is read from the repository's central ``VERSION`` file.
"""
from pathlib import Path

BACKEND_NAME = "PS5 SaveGuard"


def _read_version() -> str:
    try:
        return (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="ascii").strip()
    except OSError:
        return "0.0.0"


BACKEND_VERSION = _read_version()
BUILD_DATE = "2027-01-01"

# Version of the GUI <-> backend interface (JSON-RPC methods and payload shapes).
API_VERSION = "1.0"
API_PROTOCOL = "jsonrpc-2.0"

# Schema versions of persisted documents.
CONFIG_SCHEMA_VERSION = 1
BACKUP_SCHEMA_VERSION = 1
STATE_SCHEMA_VERSION = 1

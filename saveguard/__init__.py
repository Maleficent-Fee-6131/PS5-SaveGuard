"""PS5 SaveGuard backend package.

Public entry points:
* ``python -m saveguard serve``  – live service (uses the PS5Upload engine)
* ``python -m saveguard mock``   – mock backend for GUI development
* ``python -m saveguard call``   – tiny JSON-RPC command line client
"""

from .version import (
    API_PROTOCOL,
    API_VERSION,
    BACKEND_NAME,
    BACKEND_VERSION,
    BUILD_DATE,
)

__version__ = BACKEND_VERSION

__all__ = [
    "API_PROTOCOL",
    "API_VERSION",
    "BACKEND_NAME",
    "BACKEND_VERSION",
    "BUILD_DATE",
    "__version__",
]

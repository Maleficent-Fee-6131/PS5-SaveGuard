"""Shared test helpers."""

from __future__ import annotations

import time
from typing import Any

from saveguard.service import create_mock_service


def rpc(service: Any, method: str, params: dict[str, Any] | None = None, req_id: Any = 1) -> dict[str, Any]:
    status, response = service.handle_request(
        {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
    )
    response["_http_status"] = status
    return response


def result(response: dict[str, Any]) -> Any:
    if "result" not in response:
        raise AssertionError(f"expected result, got error: {response.get('error')}")
    return response["result"]


def error_code(response: dict[str, Any]) -> Any:
    return (response.get("error") or {}).get("code")


def wait_op(service: Any, op_id: str, timeout: float = 10.0) -> dict[str, Any]:
    op = service.engine.wait_for_operation(op_id, timeout)
    if op is None:
        raise AssertionError(f"operation {op_id} did not finish within {timeout}s")
    return op


def make_service(tmp: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("backup_delay", 0.02)
    kwargs.setdefault("restore_delay", 0.01)
    kwargs.setdefault("poll_interval", 0.02)
    return create_mock_service(tmp, **kwargs)


def wait_until(predicate: Any, timeout: float = 5.0, interval: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def latest_backup_for(service: Any, title_id: str, user_id: str | None = None) -> dict[str, Any] | None:
    params: dict[str, Any] = {"title_id": title_id, "limit": 1000}
    if user_id:
        params["user_id"] = user_id
    items = service.engine.get_backups(params)["backups"]
    return items[0] if items else None

"""Command line entry point: ``python -m saveguard <serve|mock|call|version>``."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import version
from .server import create_http_server
from .service import create_live_service, create_mock_service
from .util import remove_tree

DEFAULT_LIVE_PORT = 8730
DEFAULT_MOCK_PORT = 8731

_SCENARIOS: dict[str, dict[str, Any]] = {
    "default": {},
    "usb-removed": {"usb_attached": False},
    "m2-removed": {"m2_attached": False},
    "both-removed": {"usb_attached": False, "m2_attached": False},
    "restore-fails": {"restore_fails": True},
    "service-unreachable": {"service_unreachable": True},
}


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def _port(value: Any) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("Port must be an integer")
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("Port must be between 0 and 65535")
    return port


def _positive_float(value: str) -> float:
    try:
        f = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a number")
    if f <= 0 or f > 120:
        raise argparse.ArgumentTypeError("must be greater than 0 and at most 120")
    return f


def _delay_float(value: str) -> float:
    try:
        f = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a number")
    if f < 0 or f > 120:
        raise argparse.ArgumentTypeError("must be between 0 and 120")
    return f


def _env_port(name: str, default: int) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        port = int(raw)
    except ValueError:
        return default
    return port if 0 <= port <= 65535 else default


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m saveguard",
        description="PS5 SaveGuard backend (service + backup engine + mock)",
    )
    parser.add_argument("--version", action="version", version=f"PS5 SaveGuard {version.BACKEND_VERSION} (API {version.API_VERSION})")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common_server_args(p: argparse.ArgumentParser, default_port: int) -> None:
        p.add_argument("--host", default=_env("SG_HOST", "127.0.0.1"), help="Listen address (default 127.0.0.1, LAN requires --token)")
        p.add_argument("--port", type=_port, default=_env_port("SG_PORT", default_port), help=f"TCP port (default {default_port})")
        p.add_argument("--token", default=_env("SG_TOKEN"), help="Access token (Bearer / X-SaveGuard-Token); required for non-local addresses")
        p.add_argument("--cors-origin", action="append", default=[], metavar="ORIGIN", help="Allowed browser CORS origin such as http://localhost:5173 (repeatable, * allows all)")
        p.add_argument("--log-echo", action="store_true", help="Also log to stderr")

    p_serve = sub.add_parser("serve", help="Start live service using the running PS5Upload engine")
    add_common_server_args(p_serve, DEFAULT_LIVE_PORT)
    p_serve.add_argument("--data-dir", default=_env("SG_DATA_DIR"), help="Data directory (default %%LOCALAPPDATA%%/PS5SaveGuard or ~/.local/share/ps5-saveguard)")
    p_serve.add_argument("--config", default=_env("SG_CONFIG"), help="Path to config.json (default <data-dir>/config.json)")
    p_serve.add_argument("--ps5upload-url", default=_env("SG_PS5UPLOAD_URL", "http://127.0.0.1:19113"), help="PS5Upload engine base URL (default http://127.0.0.1:19113)")
    p_serve.add_argument("--console", default=_env("SG_CONSOLE"), help="PS5 address (defaults to the console in PS5Upload)")
    p_serve.add_argument("--poll-interval", type=_positive_float, default=2.0, help="Game detection interval in seconds (default 2.0)")

    p_mock = sub.add_parser("mock", help="Start mock backend without a console or PS5Upload")
    add_common_server_args(p_mock, DEFAULT_MOCK_PORT)
    p_mock.add_argument("--data-dir", default=_env("SG_DATA_DIR"), help="Data directory (default <Temp>/ps5-saveguard-mock, reset unless --keep-data is set)")
    p_mock.add_argument("--config", default=None, help="Custom configuration (default <data-dir>/config.json)")
    p_mock.add_argument("--keep-data", action="store_true", help="Keep existing mock data directory")
    p_mock.add_argument("--scenario", choices=sorted(_SCENARIOS), default="default", help="Initial scenario")
    p_mock.add_argument("--backup-delay", type=_delay_float, default=1.6, help="Simulated backup duration in seconds (default 1.6)")
    p_mock.add_argument("--restore-delay", type=_delay_float, default=1.0, help="Simulated restore duration in seconds (default 1.0)")
    p_mock.add_argument("--poll-interval", type=_positive_float, default=1.0, help="Game detection interval in seconds (default 1.0)")

    p_call = sub.add_parser("call", help="Send a JSON-RPC request and print the response")
    p_call.add_argument("method", help="Method name, e.g. get_status")
    p_call.add_argument("params", nargs="?", default="{}", help="Parameters as a JSON object (default {})")
    p_call.add_argument("--url", default=_env("SG_URL", f"http://127.0.0.1:{DEFAULT_MOCK_PORT}/rpc"), help="RPC endpoint URL")
    p_call.add_argument("--token", default=_env("SG_TOKEN"), help="Access token")

    sub.add_parser("version", help="Print version")
    return parser


def _default_live_data_dir() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "PS5SaveGuard"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "ps5-saveguard"


def _banner(service: Any, host: str, port: int, token: str | None) -> None:
    mode = service.adapter.mode
    lines = [
        f"PS5 SaveGuard {version.BACKEND_VERSION} (API {version.API_VERSION}) - {mode}",
        f"  RPC   : http://{host}:{port}/rpc",
        f"  Health: http://{host}:{port}/health",
        f"  Data  : {service.data_dir}",
        f"  Config: {service.config_manager.path}",
        f"  Auth  : {'Token required' if token else 'No token (local use only)'}",
    ]
    if mode == "mock":
        lines.append("  Mock includes 10 games, sample backups and mock.set_scenario")
    else:
        lines.append("  Live requires PS5Upload with a configured backup folder")
    print("\n".join(lines), file=sys.stderr, flush=True)


def _run(service: Any, host: str, port: int, token: str | None, cors: list[str]) -> int:
    try:
        server = create_http_server(service, host, port, token=token, cors_origins=cors)
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    service.start()
    _banner(service, host, server.server_port, token)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\nStopping PS5 SaveGuard ...", file=sys.stderr)
    finally:
        try:
            server.shutdown()
        except Exception:
            pass
        server.server_close()
        try:
            service.stop()
        except Exception:
            pass
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir) if args.data_dir else _default_live_data_dir()
    service = create_live_service(
        data_dir,
        config_path=args.config,
        ps5upload_url=args.ps5upload_url,
        console=args.console,
        poll_interval=args.poll_interval,
        log_echo=args.log_echo,
    )
    return _run(service, args.host, args.port, args.token, args.cors_origin)


def cmd_mock(args: argparse.Namespace) -> int:
    if args.data_dir:
        data_dir = Path(args.data_dir)
    else:
        data_dir = Path(tempfile.gettempdir()) / "ps5-saveguard-mock"
    data_dir = data_dir.resolve()
    if not args.keep_data and data_dir.exists():
        if args.config:
            cfg_path = Path(args.config).resolve()
            if cfg_path == data_dir or data_dir in cfg_path.parents:
                print("Error: --config is inside the mock data directory. Use --keep-data or choose another directory.", file=sys.stderr)
                return 2
        remove_tree(data_dir)
    service = create_mock_service(
        data_dir,
        config_path=args.config,
        backup_delay=args.backup_delay,
        restore_delay=args.restore_delay,
        poll_interval=args.poll_interval,
        log_echo=args.log_echo,
        seed=True,
    )
    scenario = _SCENARIOS.get(args.scenario) or {}
    if scenario:
        service.adapter.set_scenario(scenario)
    return _run(service, args.host, args.port, args.token, args.cors_origin)


def cmd_call(args: argparse.Namespace) -> int:
    try:
        params = json.loads(args.params)
    except json.JSONDecodeError as exc:
        print(f"Error: params contains invalid JSON: {exc}", file=sys.stderr)
        return 2
    request = {"jsonrpc": "2.0", "id": 1, "method": args.method, "params": params}
    data = json.dumps(request, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"}
    if args.token:
        headers["Authorization"] = f"Bearer {args.token}"
    req = urllib.request.Request(args.url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            status = resp.status
            body = resp.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = exc.read()
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        print(json.dumps({"error": "Service unavailable", "code": "E010", "details": str(reason)}, ensure_ascii=False, indent=2))
        return 2
    try:
        parsed = json.loads(body.decode("utf-8"))
    except Exception:
        print(body.decode("utf-8", errors="replace"))
        return 1
    print(json.dumps(parsed, ensure_ascii=False, indent=2))
    if status != 200:
        return 1
    return 0 if isinstance(parsed, dict) and "result" in parsed else 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "version":
        print(f"PS5 SaveGuard {version.BACKEND_VERSION} (API {version.API_VERSION}, config schema {version.CONFIG_SCHEMA_VERSION})")
        return 0
    if args.command == "serve":
        return cmd_serve(args)
    if args.command == "mock":
        return cmd_mock(args)
    if args.command == "call":
        return cmd_call(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

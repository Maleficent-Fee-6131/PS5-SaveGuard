"""HTTP transport for the SaveGuard JSON-RPC API (standard library only).

Endpoints
---------
POST /rpc                  JSON-RPC 2.0 (one request per HTTP call)
GET  /health               liveness, no token required
GET  /v1/icons/{title_id}  game cover (PNG or JPEG, see Content-Type)
GET  /                     short service description

Security
--------
The default bind address is 127.0.0.1.  Binding to a non-loopback address
requires an access token (``--token`` / ``SG_TOKEN``); without a token the
server refuses to start on a non-loopback host.
"""

from __future__ import annotations

import hmac
import json
import socket
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .errors import SaveGuardError
from .util import is_safe_title_id, to_iso, utc_now
from .version import API_VERSION, BACKEND_NAME, BACKEND_VERSION

MAX_BODY_BYTES = 2 * 1024 * 1024


def is_loopback_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if h in ("localhost", "::1", "[::1]"):
        return True
    try:
        return socket.inet_aton(h).startswith(b"\x7f") if "." in h else ipaddress_loopback_v6(h)
    except OSError:
        return False


def ipaddress_loopback_v6(host: str) -> bool:
    try:
        import ipaddress

        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class SaveGuardHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], handler: type[BaseHTTPRequestHandler], service: Any,
                 token: str | None = None, cors_origins: list[str] | None = None) -> None:
        self.service = service
        self.token = token or None
        self.cors_origins = list(cors_origins or [])
        super().__init__(server_address, handler)


class SaveGuardRequestHandler(BaseHTTPRequestHandler):
    server: SaveGuardHTTPServer
    protocol_version = "HTTP/1.1"
    server_version = "PS5SaveGuard/" + BACKEND_VERSION

    # -- helpers -----------------------------------------------------------

    def log_message(self, fmt: str, *args: Any) -> None:  # silence default stderr logging
        return

    def _cors_headers(self) -> dict[str, str]:
        origins = self.server.cors_origins
        if not origins:
            return {}
        origin = self.headers.get("Origin")
        if "*" in origins:
            allow = "*"
        elif origin and origin in origins:
            allow = origin
        else:
            return {}
        return {
            "Access-Control-Allow-Origin": allow,
            "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization, X-SaveGuard-Token",
            "Access-Control-Max-Age": "600",
            "Vary": "Origin",
        }

    def _send(self, status: int, payload: bytes, content_type: str, extra_headers: dict[str, str] | None = None) -> None:
        headers = {"Content-Type": content_type, "Content-Length": str(len(payload)), "Cache-Control": "no-store"}
        if self.close_connection:
            headers["Connection"] = "close"
        headers.update(self._cors_headers())
        if extra_headers:
            headers.update(extra_headers)
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def _send_json(self, status: int, obj: Any, extra_headers: dict[str, str] | None = None) -> None:
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, payload, "application/json; charset=utf-8", extra_headers)

    def _rpc_error_payload(self, code: Any, message: str, message_key: str, details: Any = None, req_id: Any = None) -> dict[str, Any]:
        err: dict[str, Any] = {"code": code, "message": message, "message_key": message_key}
        if details is not None:
            err["details"] = details
        return {"jsonrpc": "2.0", "id": req_id, "error": err}

    def _provided_token(self, query: dict[str, list[str]] | None = None) -> str | None:
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        header = self.headers.get("X-SaveGuard-Token")
        if header:
            return header.strip()
        if query:
            vals = query.get("token")
            if vals:
                return vals[0]
        return None

    def _authorized(self, query: dict[str, list[str]] | None = None) -> bool:
        token = self.server.token
        if not token:
            return True
        provided = self._provided_token(query)
        if not provided:
            return False
        return hmac.compare_digest(provided.encode("utf-8"), token.encode("utf-8"))

    def _deny_unauthorized(self) -> None:
        err = SaveGuardError("E013", "Access denied", details={"reason": "unauthorized"})
        # Close the connection after an unauthorized POST: a keep-alive socket
        # closed with unread request bytes would otherwise reset the connection
        # (and could swallow the 401 response on Windows).
        self.close_connection = True
        self._send_json(401, {"jsonrpc": "2.0", "id": None, "error": err.to_dict()}, {"WWW-Authenticate": "Bearer"})

    def _path_and_query(self) -> tuple[str, dict[str, list[str]]]:
        parsed = urllib.parse.urlsplit(self.path)
        return parsed.path, urllib.parse.parse_qs(parsed.query, keep_blank_values=True)

    # -- HTTP verbs --------------------------------------------------------

    def do_OPTIONS(self) -> None:  # noqa: N802
        if not self._cors_headers():
            self._send_json(404, {"error": "not_found"})
            return
        self.send_response(204)
        for key, value in self._cors_headers().items():
            self.send_header(key, value)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path, query = self._path_and_query()
        if path == "/health":
            self._send_json(200, {"ok": True, "service": BACKEND_NAME, "version": BACKEND_VERSION, "api_version": API_VERSION, "time": to_iso(utc_now())})
            return
        if path == "/rpc":
            self._send_json(405, {"error": "method_not_allowed"}, {"Allow": "POST"})
            return
        if not self._authorized(query):
            self._deny_unauthorized()
            return
        if path == "/":
            self._send_json(200, {
                "name": BACKEND_NAME, "version": BACKEND_VERSION, "api_version": API_VERSION,
                "rpc": "POST /rpc", "health": "GET /health", "icons": "GET /v1/icons/{title_id}",
                "mode": self.server.service.adapter.mode,
            })
            return
        if path.startswith("/v1/icons/"):
            title_id = path[len("/v1/icons/"):].strip().upper()
            if not is_safe_title_id(title_id):
                self._send_json(400, {"error": "invalid_title_id"})
                return
            try:
                icon = self.server.service.engine.get_icon(title_id)
            except Exception:
                icon = None
            if icon is None:
                self._send_json(404, {"error": "icon_not_found", "title_id": title_id})
                return
            data, mime = icon
            self._send(200, data, mime, {"Cache-Control": "public, max-age=3600"})
            return
        self._send_json(404, {"error": "not_found", "path": path})

    def do_POST(self) -> None:  # noqa: N802
        path, query = self._path_and_query()
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if path != "/rpc":
            if 0 < length <= MAX_BODY_BYTES:
                self.rfile.read(length)
            self.close_connection = True
            self._send_json(404, {"error": "not_found", "path": path})
            return
        if length < 0 or length > MAX_BODY_BYTES:
            self.close_connection = True
            self._send_json(413, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Request too large or invalid Content-Length"}})
            return
        # Read the body before answering so an early 401/400 never leaves
        # unread bytes on a keep-alive connection.
        raw = self.rfile.read(length) if length else b""
        if not self._authorized(query):
            self._deny_unauthorized()
            return
        try:
            request = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error", "data": {"reason": str(exc)}}})
            return
        status, response = self.server.service.handle_request(request)
        self._send_json(status, response)

    def _method_not_allowed(self) -> None:
        self._send_json(405, {"error": "method_not_allowed"}, {"Allow": "GET, POST, OPTIONS"})

    def do_PUT(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_DELETE(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_PATCH(self) -> None:  # noqa: N802
        self._method_not_allowed()


def create_http_server(
    service: Any,
    host: str = "127.0.0.1",
    port: int = 8730,
    *,
    token: str | None = None,
    cors_origins: list[str] | None = None,
) -> SaveGuardHTTPServer:
    """Create (but do not start) the HTTP server for a service."""
    if not is_loopback_host(host) and not token:
        raise ValueError(
            "Binding to a non-loopback address requires an access token (--token / SG_TOKEN). "
            "Refusing to expose the unauthenticated API to the network."
        )
    return SaveGuardHTTPServer((host, int(port)), SaveGuardRequestHandler, service, token=token, cors_origins=cors_origins)


def serve_forever_in_thread(server: SaveGuardHTTPServer) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, name="saveguard-http", daemon=True)
    thread.start()
    return thread

"""Zero-dependency HTTP + SSE dashboard server for 0-Token live monitoring."""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from engine.config import list_workers
from engine.db import WorkbenchDB
from engine.quota import get_quota_snapshot

HTML_PATH = Path(__file__).resolve().parent / "index.html"


def build_state_payload(db: WorkbenchDB) -> dict[str, Any]:
    tasks = db.list_tasks(limit=40)
    for task in tasks:
        task["recent_events"] = db.get_events(task["id"], limit=30)[-12:]
    return {
        "ts": time.time(),
        "daemon_pid": os.getpid(),
        "workers": list_workers(include_disabled=True),
        "tasks": tasks,
        "active_tree": db.get_active_call_tree(),
        "patrol_logs": db.get_patrol_logs(limit=15),
    }


def build_quota_payload(db: WorkbenchDB, *, force_refresh: bool = False) -> dict[str, Any]:
    snapshot = get_quota_snapshot(force_refresh, db=db)
    running = int(snapshot.get("running_tasks") or 0)
    alert = bool(snapshot.get("alert"))
    mood = "alert" if alert else ("working" if running > 0 else "idle")
    return {"ok": True, "pet_mood": mood, **snapshot}


class _WorkbenchHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], handler_cls: type[BaseHTTPRequestHandler], db: WorkbenchDB) -> None:
        self.db = db
        self.stop_event = threading.Event()
        super().__init__(server_address, handler_cls)


class DashboardServer:
    """Thread-backed HTTP + SSE dashboard server with synchronous start/stop."""

    def __init__(self, httpd: _WorkbenchHTTPServer, thread: threading.Thread) -> None:
        self._httpd = httpd
        self._thread = thread
        self.server_address = httpd.server_address

    def stop(self) -> None:
        self._httpd.stop_event.set()
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=3.0)


def _make_handler() -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", body)

        def _drain_body(self) -> None:
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                length = 0
            if length > 0:
                self.rfile.read(min(length, 1024 * 1024))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            db: WorkbenchDB = self.server.db  # type: ignore[attr-defined]

            if path in ("/", "/index.html"):
                self._send_bytes(200, "text/html; charset=utf-8", HTML_PATH.read_bytes())
                return

            if path == "/api/state":
                self._send_json(200, build_state_payload(db))
                return

            if path == "/api/quota":
                force_refresh = "1" in query.get("refresh", [])
                self._send_json(200, build_quota_payload(db, force_refresh=force_refresh))
                return

            if path == "/api/stream":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                stop_event: threading.Event = self.server.stop_event  # type: ignore[attr-defined]
                try:
                    while not stop_event.is_set():
                        payload = json.dumps(build_state_payload(db), ensure_ascii=False)
                        self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        if stop_event.wait(2.0):
                            break
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                return

            self._send_bytes(404, "text/plain; charset=utf-8", b"Not Found")

        def do_POST(self) -> None:  # noqa: N802
            self._drain_body()
            path = urlparse(self.path).path
            parts = [unquote(p) for p in path.strip("/").split("/") if p]
            db: WorkbenchDB = self.server.db  # type: ignore[attr-defined]

            if len(parts) == 4 and parts[0] == "api" and parts[1] == "tasks":
                tid, action = parts[2], parts[3]
                if action == "approve":
                    task = db.approve_plan_or_task(tid)
                    self._send_json(200, {"ok": bool(task), "task": task})
                    return
                if action == "cancel":
                    task = db.get_task(tid)
                    pid = task.get("pid") if task else None
                    if pid and pid != os.getpid():
                        try:
                            os.kill(int(pid), signal.SIGTERM)
                        except OSError:
                            pass
                    ok = db.cancel_task(tid)
                    self._send_json(200, {"ok": ok})
                    return

            self._send_bytes(404, "text/plain; charset=utf-8", b"Not Found")

    return Handler


def start_dashboard_server(db: WorkbenchDB, host: str = "127.0.0.1", port: int = 8765) -> DashboardServer:
    httpd = _WorkbenchHTTPServer((host, int(port)), _make_handler(), db)
    thread = threading.Thread(target=httpd.serve_forever, name="workbench-dashboard", daemon=True)
    thread.start()
    return DashboardServer(httpd, thread)

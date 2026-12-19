"""Workbench daemon and local process control."""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import os
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

from .config import get_workbench_root, load_config
from .db import WorkbenchDB
from .scheduler import TaskScheduler
from .watchdog import Watchdog

SOURCE_ROOT = Path(__file__).resolve().parent.parent


def _pid_path() -> Path:
    return get_workbench_root() / "data" / "daemon.pid"


def daemon_pid() -> int | None:
    try:
        with _pid_path().open() as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                text = handle.read().strip()
                return int(text) if text.isdecimal() and int(text) > 1 else None
    except FileNotFoundError:
        pass
    return None


async def main_async(enable_dashboard: bool = True) -> None:
    pid_path = _pid_path()
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    with pid_path.open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Workbench daemon already running") from None
        lock.seek(0)
        lock.truncate()

        db = WorkbenchDB()
        scheduler = TaskScheduler(db)
        watchdog = Watchdog(db)
        server = None
        loop = asyncio.get_running_loop()

        def stop() -> None:
            scheduler.stop()
            watchdog.stop()

        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop)

        try:
            if enable_dashboard:
                from dashboard.server import start_dashboard_server

                defaults = load_config()["defaults"]
                server = start_dashboard_server(db, defaults["dashboard_host"], int(defaults["dashboard_port"]))
                print(f"Dashboard: http://{server.server_address[0]}:{server.server_address[1]}", flush=True)
            watchdog.recover_after_restart()
            db.add_patrol_log("daemon", "ok", "Daemon started")
            lock.write(f"{os.getpid()}\n")
            lock.flush()
            await asyncio.gather(scheduler.run_loop(), watchdog.run_loop())
        finally:
            stop()
            try:
                if server is not None:
                    await asyncio.to_thread(server.stop)
                db.add_patrol_log("daemon", "ok", "Daemon stopped")
            finally:
                lock.seek(0)
                lock.truncate()
                lock.flush()
                for sig in (signal.SIGINT, signal.SIGTERM):
                    loop.remove_signal_handler(sig)


def _stop_background() -> None:
    pid = daemon_pid()
    if pid is None:
        print("STOPPED")
        return
    with suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline and daemon_pid() == pid:
        time.sleep(0.1)
    if daemon_pid() == pid:
        raise RuntimeError(f"Daemon {pid} is still stopping")
    print("STOPPED")


def _start_background(enable_dashboard: bool) -> None:
    pid = daemon_pid()
    if pid is not None:
        print(f"RUNNING (PID {pid})")
        return
    path = _pid_path().parent / "logs" / "daemon.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "engine.daemon", "run"]
    if not enable_dashboard:
        command.append("--no-dashboard")
    env = {**os.environ, "AI_WORKBENCH_ROOT": str(get_workbench_root())}
    with path.open("ab") as log:
        proc = subprocess.Popen(command, cwd=SOURCE_ROOT, env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=log, start_new_session=True)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        pid = daemon_pid()
        if pid is not None:
            print(f"RUNNING (PID {pid})")
            return
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    raise RuntimeError(f"Daemon did not start. See {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Control the local AI Workbench daemon")
    parser.add_argument("action", nargs="?", choices=("run", "start", "stop", "restart", "status", "logs"), default="run")
    parser.add_argument("--no-dashboard", action="store_true", help="Run only the queue and watchdog")
    args = parser.parse_args()
    try:
        if args.action == "run":
            asyncio.run(main_async(not args.no_dashboard))
        elif args.action == "status":
            pid = daemon_pid()
            print(f"RUNNING (PID {pid})" if pid else "STOPPED")
        elif args.action == "logs":
            path = _pid_path().parent / "logs" / "daemon.log"
            with path.open("rb") as log:
                log.seek(max(0, path.stat().st_size - 16384))
                print(log.read().decode(errors="replace"), end="")
        else:
            if args.action in ("stop", "restart"):
                _stop_background()
            if args.action in ("start", "restart"):
                _start_background(not args.no_dashboard)
    except (RuntimeError, OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()

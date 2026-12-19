"""Local, rule-based patrol of silent and interrupted tasks."""

from __future__ import annotations

import asyncio
import time

from .config import load_config
from .db import WorkbenchDB


class Watchdog:
    def __init__(self, db: WorkbenchDB) -> None:
        self.db = db
        self._stop = asyncio.Event()
        self._reported: dict[str, float] = {}

    def stop(self) -> None:
        self._stop.set()

    def recover_after_restart(self) -> None:
        for task in self.db.list_tasks(status="running", limit=-1):
            self.db.finish_task(task["id"], "failed", error="Previous daemon exited during execution")

    def patrol_once(self, stall_timeout_sec: float) -> None:
        now = time.time()
        reported = {}
        for task in self.db.list_tasks(status="running", limit=-1):
            last_event = task["last_event_at"]
            if now - last_event >= stall_timeout_sec:
                task_id = task["id"]
                reported[task_id] = last_event
                if self._reported.get(task_id) != last_event:
                    self.db.add_patrol_log("stall", "warn",
                                           f"{task_id} has been silent for {int(now - last_event)} seconds")
        self._reported = reported

    async def run_loop(self) -> None:
        while not self._stop.is_set():
            interval = 30.0
            try:
                defaults = load_config()["defaults"]
                interval = max(1.0, float(defaults["patrol_interval_sec"]))
                self.patrol_once(float(defaults["stall_timeout_sec"]))
            except Exception as exc:
                self.db.add_patrol_log("watchdog", "alert", str(exc))
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

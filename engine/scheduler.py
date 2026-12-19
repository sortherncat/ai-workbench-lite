"""Task execution and cancellation for the local daemon."""

from __future__ import annotations

import asyncio
from pathlib import Path

from .adapters import build_adapter
from .config import get_worker_config, load_config
from .db import WorkbenchDB


class TaskScheduler:
    def __init__(self, db: WorkbenchDB) -> None:
        self.db = db
        self._running: dict[str, asyncio.Task] = {}
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run_loop(self, poll_interval: float = 0.75) -> None:
        try:
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception as exc:
                    self.db.add_patrol_log("scheduler", "alert", str(exc))
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=poll_interval)
                except asyncio.TimeoutError:
                    pass
        finally:
            for job in self._running.values():
                job.cancel()
            await asyncio.gather(*self._running.values(), return_exceptions=True)
            self._running.clear()

    def tick(self) -> None:
        for task_id, job in list(self._running.items()):
            if job.done():
                self._running.pop(task_id)
                if not job.cancelled() and job.exception():
                    self.db.add_patrol_log("scheduler", "alert", f"{task_id}: {job.exception()}")
            else:
                current = self.db.get_task(task_id)
                if current is None or current["status"] != "running":
                    if not job.cancelling():
                        job.cancel()

        maximum = int(load_config()["defaults"]["max_concurrency"])
        # A cancelled process can still be draining after its database slot is released.
        draining = sum(1 for job in self._running.values() if job.cancelling())
        for task in self.db.claim_tasks(maximum - draining):
            self._running[task["id"]] = asyncio.create_task(self._execute(task))

    async def _execute(self, task: dict) -> None:
        task_id = task["id"]
        try:
            cfg = get_worker_config(task["worker_id"])
            if not cfg.get("enabled", True):
                raise ValueError(f"Worker {task['worker_id']} is disabled")
            result = await build_adapter(cfg).run(
                task_id=task_id, prompt=task["prompt"], workdir=task["workdir"],
                log_path=Path(task["log_path"]), timeout_sec=task["timeout_sec"],
                on_event=lambda kind, text: self.db.add_event(task_id, kind, text),
                on_pid=lambda pid: self.db.set_pid(task_id, pid),
            )
        except asyncio.CancelledError:
            self.db.finish_task(task_id, "cancelled", error="Daemon stopped the worker")
            raise
        except Exception as exc:
            self.db.finish_task(task_id, "failed", error=str(exc))
            return

        status = "awaiting_review" if result.success else ("timeout" if result.timed_out else "failed")
        self.db.finish_task(task_id, status, summary=result.summary, error=result.error, exit_code=result.exit_code)

"""Worker interface and shared process lifecycle for CLI adapters."""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..config import get_workbench_root
from ..db import TASK_CONTEXT


@dataclass
class RunResult:
    success: bool
    exit_code: int
    summary: str = ""
    error: str = ""
    timed_out: bool = False


EventCallback = Callable[[str, str], None]
PidCallback = Callable[[int], None]
OutputParser = Callable[[str], tuple[str, str] | None]


class BaseAdapter:
    def __init__(self, worker_cfg: dict[str, Any]) -> None:
        self.cfg = worker_cfg

    async def run(self, *, task_id: str, prompt: str, workdir: str, log_path: Path,
                  timeout_sec: int, on_event: EventCallback, on_pid: PidCallback) -> RunResult:
        raise NotImplementedError

    async def run_cli(
        self, command: list[str], *, task_id: str, workdir: str, log_path: Path,
        timeout_sec: int, on_event: EventCallback, on_pid: PidCallback,
        parse_output: OutputParser,
    ) -> RunResult:
        binary = shutil.which(command[0])
        if not binary:
            return RunResult(False, -1, error=f"Worker command not found: {command[0]}")
        env = {**os.environ, "AI_WORKBENCH_ROOT": str(get_workbench_root()), TASK_CONTEXT: task_id}
        log_path.parent.mkdir(parents=True, exist_ok=True)

        with log_path.open("a", encoding="utf-8") as log:
            log.write(f"\n=== {task_id} ===\n")
            proc = await asyncio.create_subprocess_exec(
                binary, *command[1:], cwd=workdir, env=env, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                start_new_session=os.name == "posix", limit=1024 * 1024,
            )
            summary, error = "", ""

            async def collect() -> int:
                nonlocal summary, error
                assert proc.stdout is not None
                async for raw in proc.stdout:
                    line = raw.decode("utf-8", errors="replace")
                    log.write(line)
                    log.flush()
                    event = parse_output(line.strip())
                    if not event:
                        continue
                    kind, message = event
                    if kind == "message":
                        summary = message[:4000]
                    elif kind == "error":
                        error = message[:1000]
                    on_event(kind, message[:4000])
                return await proc.wait()

            try:
                on_pid(proc.pid)
                status = await asyncio.wait_for(collect(), timeout=timeout_sec)
            except asyncio.TimeoutError:
                await _stop_process(proc)
                return RunResult(False, -1, summary, "Worker timed out", timed_out=True)
            except (asyncio.CancelledError, Exception):
                await _stop_process(proc)
                raise
        if status or error:
            return RunResult(False, status or 1, summary, error or f"Worker exited with status {status}")
        return RunResult(True, 0, summary)


async def _stop_process(proc: asyncio.subprocess.Process) -> None:
    def send(sig: int) -> None:
        try:
            if os.name == "posix":
                os.killpg(proc.pid, sig)
            elif proc.returncode is None:
                proc.kill()
        except ProcessLookupError:
            pass

    async def drain() -> None:
        if proc.stdout is not None:
            while await proc.stdout.read(65536):
                pass
        await proc.wait()

    send(signal.SIGTERM)
    try:
        await asyncio.wait_for(drain(), timeout=2)
    except asyncio.TimeoutError:
        send(signal.SIGKILL if os.name == "posix" else signal.SIGTERM)
        await asyncio.wait_for(drain(), timeout=2)

"""SQLite task queue, event journal, and active agent hierarchy."""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .config import get_workbench_root, load_config

ACTIVE_STATUSES = ("pending_approval", "queued", "running")
CALL_TREE_ACTIVE_STATUSES = ACTIVE_STATUSES
TERMINAL_STATUSES = ("approved", "failed", "timeout", "cancelled")
ALLOWED_AGENT_LEVELS = ("P1", "P2", "P3")
CHILD_LEVELS = {"P0": ALLOWED_AGENT_LEVELS, "P1": ("P2", "P3"), "P2": ("P3",)}
TASK_CONTEXT = "AI_WORKBENCH_TASK_ID"
_STATUS_SLOTS = ", ".join("?" for _ in ACTIVE_STATUSES)


class WorkbenchDB:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else get_workbench_root() / "data" / "state.db"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    parent_plan_id TEXT NOT NULL DEFAULT '',
                    parent_task_id TEXT NOT NULL DEFAULT '',
                    agent_level TEXT NOT NULL DEFAULT 'P1',
                    title TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    worker_id TEXT NOT NULL,
                    workdir TEXT NOT NULL,
                    tier TEXT NOT NULL DEFAULT 'L1',
                    status TEXT NOT NULL,
                    depends_on TEXT NOT NULL DEFAULT '[]',
                    pid INTEGER,
                    timeout_sec INTEGER NOT NULL,
                    created_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL,
                    last_event_at REAL NOT NULL,
                    exit_code INTEGER,
                    summary TEXT,
                    error TEXT,
                    attempt INTEGER NOT NULL DEFAULT 1,
                    review_verdict TEXT,
                    review_feedback TEXT,
                    log_path TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_status_created ON tasks(status, created_at);
                CREATE TABLE IF NOT EXISTS task_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    ts REAL NOT NULL,
                    event_type TEXT NOT NULL,
                    content TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_task_events_task_id ON task_events(task_id, id);
                CREATE TABLE IF NOT EXISTS patrol_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    check_name TEXT NOT NULL,
                    level TEXT NOT NULL,
                    message TEXT NOT NULL
                );
            """)
            conn.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(tasks)")}
            if "parent_task_id" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN parent_task_id TEXT NOT NULL DEFAULT ''")
            if "agent_level" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN agent_level TEXT NOT NULL DEFAULT 'P2'")

    @contextmanager
    def _connection(self, *, write: bool = False):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                if write:
                    conn.execute("BEGIN IMMEDIATE")
                yield conn
        finally:
            conn.close()

    def create_task(self, **task: Any) -> dict[str, Any]:
        return self.create_tasks([task])[0]

    def create_tasks(self, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not isinstance(tasks, list) or not tasks:
            raise ValueError("At least one task is required")
        with self._connection(write=True) as conn:
            return [self._insert_task(conn, **task) for task in tasks]

    def _insert_task(
        self, conn: sqlite3.Connection, *, title: str, prompt: str, worker_id: str,
        workdir: str = ".", tier: str = "L1", require_approval: bool = False,
        parent_plan_id: str = "", parent_task_id: str = "", agent_level: str = "",
        depends_on: list[str] | None = None, timeout_sec: int | None = None,
    ) -> dict[str, Any]:
        caller = os.environ.get(TASK_CONTEXT, "").strip()
        parent_id = (parent_task_id or "").strip()
        parent_id = "" if parent_id == "P0" else parent_id
        if caller:
            caller_task = conn.execute("SELECT agent_level FROM tasks WHERE id = ?", (caller,)).fetchone()
            if not caller_task:
                raise ValueError("Current worker task was not found")
            if caller_task["agent_level"].upper() == "P3":
                raise ValueError("P3 agents cannot spawn subtasks")
            if parent_task_id and parent_id != caller:
                raise ValueError("A worker can only dispatch under its own task")
            parent_id = caller

        parent_level = "P0"
        if parent_id:
            parent = conn.execute("SELECT agent_level FROM tasks WHERE id = ?", (parent_id,)).fetchone()
            if not parent:
                raise ValueError(f"Parent task not found: {parent_id}")
            parent_level = parent["agent_level"].upper()
            if parent_level == "P3":
                raise ValueError("P3 agents cannot spawn subtasks")

        allowed = CHILD_LEVELS.get(parent_level, ())
        level = (agent_level or (allowed[0] if allowed else "")).strip().upper()
        if level not in allowed:
            raise ValueError(f"{parent_level} cannot dispatch {level}")
        if not all(isinstance(value, str) and value.strip() for value in (title, prompt, worker_id, workdir)):
            raise ValueError("title, prompt, worker_id, and workdir must be nonempty strings")
        if not isinstance(require_approval, bool):
            raise ValueError("require_approval must be a boolean")
        if tier not in ("L1", "L2"):
            raise ValueError("tier must be L1 or L2")
        if timeout_sec is None:
            timeout_sec = int(load_config()["defaults"]["default_timeout_sec"])
        if type(timeout_sec) is not int or timeout_sec < 1:
            raise ValueError("timeout_sec must be a positive integer")
        if depends_on is not None and (
            not isinstance(depends_on, list) or any(not isinstance(dep, str) for dep in depends_on)
        ):
            raise ValueError("depends_on must contain task IDs")
        dependencies = list(dict.fromkeys(depends_on or []))
        for dep in dependencies:
            if not conn.execute("SELECT 1 FROM tasks WHERE id = ?", (dep,)).fetchone():
                raise ValueError(f"Dependency task not found: {dep}")

        now = time.time()
        task_id = f"t-{uuid.uuid4().hex}"
        status = "pending_approval" if require_approval else "queued"
        directory = (get_workbench_root() / Path(workdir).expanduser()).resolve()
        log_path = self.db_path.parent / "logs" / f"{task_id}.log"
        row = conn.execute("""
            INSERT INTO tasks (id, parent_plan_id, parent_task_id, agent_level, title, prompt,
                worker_id, workdir, tier, status, depends_on, timeout_sec, created_at, last_event_at, log_path)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            RETURNING *
        """, (task_id, parent_plan_id or "", parent_id, level, title, prompt, worker_id,
              str(directory), tier, status, json.dumps(dependencies), timeout_sec, now, now, str(log_path))).fetchone()
        self._event(conn, task_id, "status", f"Created {level} task ({status})", now)
        return self._task(row)

    @staticmethod
    def _task(row: sqlite3.Row) -> dict[str, Any]:
        task = dict(row)
        task["depends_on"] = json.loads(task["depends_on"])
        return task

    @staticmethod
    def _event(conn: sqlite3.Connection, task_id: str, event_type: str, content: str, now: float) -> None:
        conn.execute("INSERT INTO task_events (task_id, ts, event_type, content) VALUES (?, ?, ?, ?)",
                     (task_id, now, event_type, content[:4000]))
        conn.execute("UPDATE tasks SET last_event_at = ? WHERE id = ?", (now, task_id))

    def add_event(self, task_id: str, event_type: str, content: str) -> None:
        with self._connection() as conn:
            self._event(conn, task_id, event_type, content, time.time())

    def get_events(self, task_id: str, after_id: int | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._connection() as conn:
            if after_id is None:
                rows = conn.execute(
                    "SELECT * FROM task_events WHERE task_id = ? ORDER BY id DESC LIMIT ?", (task_id, limit))
                return [dict(row) for row in rows][::-1]
            rows = conn.execute(
                "SELECT * FROM task_events WHERE task_id = ? AND id > ? ORDER BY id LIMIT ?", (task_id, after_id, limit))
            return [dict(row) for row in rows]

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task(row) if row else None

    def list_tasks(self, *, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        condition = " WHERE status = ?" if status else ""
        values = (status, limit) if status else (limit,)
        with self._connection() as conn:
            rows = conn.execute(f"SELECT * FROM tasks{condition} ORDER BY created_at DESC LIMIT ?", values)
            return [self._task(row) for row in rows]

    def count_running(self) -> int:
        with self._connection() as conn:
            return conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'running'").fetchone()[0]

    def claim_tasks(self, max_concurrency: int) -> list[dict[str, Any]]:
        """Claim ready work and fail tasks with unsuccessful prerequisites in one transaction."""
        claimed = []
        with self._connection(write=True) as conn:
            slots = max_concurrency - conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE status = 'running'").fetchone()[0]
            if slots <= 0:
                return []
            rows = conn.execute("SELECT * FROM tasks WHERE status = 'queued' ORDER BY created_at").fetchall()
            for row in rows:
                task = self._task(row)
                dependencies = [conn.execute("SELECT status FROM tasks WHERE id = ?", (dep,)).fetchone()
                                for dep in task["depends_on"]]
                now = time.time()
                if any(dep is None or dep["status"] in ("failed", "timeout", "cancelled") for dep in dependencies):
                    message = "Prerequisite did not complete successfully"
                    conn.execute("UPDATE tasks SET status = 'failed', finished_at = ?, error = ? WHERE id = ?",
                                 (now, message, task["id"]))
                    self._event(conn, task["id"], "error", message, now)
                    continue
                if any(dep["status"] not in ("awaiting_review", "approved") for dep in dependencies):
                    continue
                conn.execute("UPDATE tasks SET status = 'running', started_at = ? WHERE id = ?", (now, task["id"]))
                self._event(conn, task["id"], "status", "Started", now)
                claimed.append({**task, "status": "running", "started_at": now})
                if len(claimed) == slots:
                    break
        return claimed

    def set_pid(self, task_id: str, pid: int) -> None:
        with self._connection() as conn:
            conn.execute("UPDATE tasks SET pid = ? WHERE id = ? AND status = 'running'", (pid, task_id))

    def finish_task(self, task_id: str, status: str, *, summary: str = "", error: str = "",
                    exit_code: int | None = None) -> bool:
        now = time.time()
        with self._connection() as conn:
            update = conn.execute("""
                UPDATE tasks SET status = ?, finished_at = ?, summary = ?, error = ?, exit_code = ?, pid = NULL
                WHERE id = ? AND status = 'running'
            """, (status, now, summary, error, exit_code, task_id))
            if update.rowcount:
                self._event(conn, task_id, "error" if error else "status", error or status, now)
            return bool(update.rowcount)

    def approve_plan_or_task(self, task_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            update = conn.execute("UPDATE tasks SET status = 'queued' WHERE id = ? AND status = 'pending_approval'",
                                  (task_id,))
            if update.rowcount:
                self._event(conn, task_id, "status", "Approved for execution", time.time())
        return self.get_task(task_id)

    def review_task(self, task_id: str, verdict: str, feedback: str = "", reassign_worker_id: str = "") -> dict[str, Any]:
        now = time.time()
        with self._connection(write=True) as conn:
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not task or task["status"] != "awaiting_review":
                raise ValueError("Task is not awaiting review")
            if verdict == "approved":
                conn.execute("UPDATE tasks SET status = 'approved', review_verdict = ?, review_feedback = ? WHERE id = ?",
                             (verdict, feedback, task_id))
            elif verdict == "rework":
                conn.execute("""
                    UPDATE tasks SET status = 'queued', attempt = attempt + 1, worker_id = ?, prompt = ?,
                        review_verdict = ?, review_feedback = ?, summary = NULL, error = NULL,
                        started_at = NULL, finished_at = NULL, exit_code = NULL
                    WHERE id = ?
                """, (reassign_worker_id or task["worker_id"], f"{task['prompt']}\n\nReview feedback: {feedback}",
                      verdict, feedback, task_id))
            else:
                raise ValueError("verdict must be approved or rework")
            self._event(conn, task_id, "review", f"{verdict}: {feedback}", now)
            return self._task(conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())

    def cancel_task(self, task_id: str) -> bool:
        now = time.time()
        with self._connection() as conn:
            update = conn.execute(
                f"UPDATE tasks SET status = 'cancelled', finished_at = ?, pid = NULL "
                f"WHERE id = ? AND status IN ({_STATUS_SLOTS})", (now, task_id, *ACTIVE_STATUSES))
            if update.rowcount:
                self._event(conn, task_id, "status", "Cancelled", now)
            return bool(update.rowcount)

    def get_active_call_tree(self) -> dict[str, Any]:
        with self._connection() as conn:
            rows = conn.execute(f"""
                SELECT id, parent_task_id, agent_level, title, worker_id, tier, status, created_at, started_at
                FROM tasks WHERE status IN ({_STATUS_SLOTS}) ORDER BY created_at, id
            """, ACTIVE_STATUSES)
            nodes = {row["id"]: {**dict(row), "level": row["agent_level"].upper(), "children": []} for row in rows}

        root = {"id": "P0", "level": "P0", "agent_level": "P0", "title": "大总管",
                "status": "online", "children": [], "active_count": len(nodes)}
        for node in nodes.values():
            parent = nodes.get(node["parent_task_id"])
            if parent and node["level"] in CHILD_LEVELS.get(parent["level"], ()):
                parent["children"].append(node)
            else:
                if node["parent_task_id"]:
                    node["orphan_parent"] = True
                root["children"].append(node)
        return root

    def add_patrol_log(self, check_name: str, level: str, message: str) -> None:
        with self._connection() as conn:
            conn.execute("INSERT INTO patrol_logs (ts, check_name, level, message) VALUES (?, ?, ?, ?)",
                         (time.time(), check_name, level, message))
            conn.execute("DELETE FROM patrol_logs WHERE id <= (SELECT MAX(id) - 500 FROM patrol_logs)")

    def get_patrol_logs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute("SELECT * FROM patrol_logs ORDER BY id DESC LIMIT ?", (limit,))
            return [dict(row) for row in rows]

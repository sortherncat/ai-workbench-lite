#!/usr/bin/env python3
"""Zero-dependency stdio MCP server for ai-workbench-lite (P0-P3 orchestrator)."""

from __future__ import annotations

import json
import os
import signal
import sys
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.config import get_workbench_root, list_workers, load_config
from engine.daemon import daemon_pid
from engine.db import WorkbenchDB

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "ai-workbench-lite", "version": "0.1.0"}

DB = WorkbenchDB()


def _daemon_status() -> dict[str, Any]:
    pid = daemon_pid()
    defaults = load_config()["defaults"]
    host = defaults.get("dashboard_host", "127.0.0.1")
    port = int(defaults.get("dashboard_port", 8765))
    return {
        "daemon_running": pid is not None,
        "daemon_pid": pid,
        "dashboard_url": f"http://{host}:{port}",
        "workbench_root": str(get_workbench_root()),
    }


TOOLS: list[dict[str, Any]] = [
    {
        "name": "workbench_list_workers",
        "description": "List available subordinate workers, adapter readiness, and local daemon status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_disabled": {
                    "type": "boolean",
                    "description": "Include disabled workers.",
                    "default": False,
                }
            },
        },
    },
    {
        "name": "workbench_dispatch_tasks",
        "description": (
            "Dispatch one or more subtasks with P0-P3 hierarchy enforcement. "
            "Set parent_task_id (empty or 'P0' for top-level) and agent_level ('P1', 'P2', or 'P3'). "
            "P3 agents are leaf workers and cannot dispatch subtasks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "require_approval": {
                    "type": "boolean",
                    "description": "If true, tasks stay in pending_approval until approved.",
                    "default": False,
                },
                "parent_task_id": {
                    "type": "string",
                    "description": "Default parent task ID for items in this batch (empty or 'P0' for root).",
                    "default": "",
                },
                "tasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "Short task title"},
                            "prompt": {"type": "string", "description": "Self-contained worker prompt"},
                            "worker_id": {"type": "string", "description": "Worker ID from workbench_list_workers"},
                            "workdir": {"type": "string", "description": "Working directory (relative to workbench root or absolute)", "default": "."},
                            "tier": {"type": "string", "enum": ["L1", "L2"], "default": "L1"},
                            "parent_task_id": {"type": "string", "description": "Optional parent task ID (empty or 'P0' for P0 root)"},
                            "agent_level": {"type": "string", "enum": ["P1", "P2", "P3"], "description": "Target hierarchy level (P1/P2/P3)"},
                            "depends_on": {"type": "array", "items": {"type": "string"}},
                            "timeout_sec": {"type": "integer", "default": 600},
                        },
                        "required": ["title", "prompt", "worker_id"],
                    },
                },
            },
            "required": ["tasks"],
        },
    },
    {
        "name": "workbench_approve_tasks",
        "description": "Approve pending_approval L2 tasks so the scheduler can execute them.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                }
            },
            "required": ["task_ids"],
        },
    },
    {
        "name": "workbench_get_status",
        "description": "Inspect a task's status and recent events, or list recent tasks and the active P0-P3 call tree.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Optional task ID to inspect."},
                "status_filter": {"type": "string", "description": "Optional status filter when listing."},
                "limit": {"type": "integer", "default": 15},
            },
        },
    },
    {
        "name": "workbench_review_task",
        "description": "Record an orchestrator review verdict ('approved' or 'rework') for an awaiting_review task.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "verdict": {"type": "string", "enum": ["approved", "rework"]},
                "feedback": {"type": "string", "default": ""},
                "new_worker_id": {"type": "string", "default": ""},
            },
            "required": ["task_id", "verdict"],
        },
    },
    {
        "name": "workbench_cancel_task",
        "description": "Cancel a pending_approval, queued, or running task.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "workbench_patrol_status",
        "description": "Inspect recent 0-Token watchdog patrol logs and daemon health.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 10},
            },
        },
    },
]


def _handle_tool_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "workbench_list_workers":
        return {
            "daemon": _daemon_status(),
            "running_tasks": DB.count_running(),
            "workers": list_workers(include_disabled=bool(args.get("include_disabled", False))),
        }

    if name == "workbench_dispatch_tasks":
        items = args.get("tasks") or []
        if not isinstance(items, list) or not items:
            raise ValueError("tasks must be a non-empty list")
        plan_id = f"plan-{uuid.uuid4().hex[:6]}"
        req_app = bool(args.get("require_approval", False))
        batch_parent = str(args.get("parent_task_id") or "")
        specs = []
        for item in items:
            specs.append({
                "title": item["title"],
                "prompt": item["prompt"],
                "worker_id": item["worker_id"],
                "workdir": item.get("workdir") or ".",
                "tier": item.get("tier", "L2" if req_app else "L1"),
                "require_approval": req_app,
                "parent_plan_id": plan_id,
                "parent_task_id": str(item.get("parent_task_id") if item.get("parent_task_id") is not None else batch_parent),
                "agent_level": str(item.get("agent_level") or ""),
                "depends_on": item.get("depends_on") or [],
                "timeout_sec": int(item.get("timeout_sec")) if item.get("timeout_sec") is not None else None,
            })
        tasks = DB.create_tasks(specs)
        created = [
            {
                "id": task["id"],
                "title": task["title"],
                "worker_id": task["worker_id"],
                "agent_level": task["agent_level"],
                "parent_task_id": task["parent_task_id"] or "P0",
                "status": task["status"],
                "tier": task["tier"],
            }
            for task in tasks
        ]
        return {"plan_id": plan_id, "daemon": _daemon_status(), "created": created}

    if name == "workbench_approve_tasks":
        approved = []
        for tid in args.get("task_ids", []):
            task = DB.approve_plan_or_task(tid)
            if task:
                approved.append({"id": task["id"], "status": task["status"]})
        return {"approved": approved, "daemon": _daemon_status()}

    if name == "workbench_get_status":
        tid = args.get("task_id")
        if tid:
            task = DB.get_task(tid)
            if not task:
                return {"error": f"Task not found: {tid}"}
            events = DB.get_events(tid, limit=50)[-8:]
            duration = None
            if task.get("started_at"):
                end = task.get("finished_at") or time.time()
                duration = round(float(end) - float(task["started_at"]), 1)
            return {
                "id": task["id"],
                "parent_task_id": task["parent_task_id"] or "P0",
                "agent_level": task["agent_level"],
                "title": task["title"],
                "worker_id": task["worker_id"],
                "workdir": task["workdir"],
                "status": task["status"],
                "tier": task["tier"],
                "attempt": task["attempt"],
                "duration_sec": duration,
                "exit_code": task["exit_code"],
                "summary": task["summary"],
                "error": task["error"],
                "log_path": task["log_path"],
                "recent_events": events,
            }

        tasks = DB.list_tasks(status=args.get("status_filter"), limit=int(args.get("limit", 15)))
        compact = [
            {
                "id": t["id"],
                "parent_task_id": t["parent_task_id"] or "P0",
                "agent_level": t["agent_level"],
                "title": t["title"],
                "worker_id": t["worker_id"],
                "tier": t["tier"],
                "status": t["status"],
                "attempt": t["attempt"],
                "error": (t["error"] or "")[:200] if t["error"] else None,
            }
            for t in tasks
        ]
        return {"daemon": _daemon_status(), "active_tree": DB.get_active_call_tree(), "tasks": compact}

    if name == "workbench_review_task":
        updated = DB.review_task(
            args["task_id"],
            args["verdict"],
            feedback=str(args.get("feedback") or "").strip(),
            reassign_worker_id=str(args.get("new_worker_id") or "").strip(),
        )
        return {
            "id": updated["id"],
            "status": updated["status"],
            "attempt": updated["attempt"],
            "worker_id": updated["worker_id"],
        }

    if name == "workbench_cancel_task":
        tid = args["task_id"]
        task = DB.get_task(tid)
        if not task:
            return {"error": f"Task not found: {tid}"}
        pid = task.get("pid")
        if pid and pid != os.getpid():
            try:
                os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass
        cancelled = DB.cancel_task(tid)
        latest = DB.get_task(tid)
        return {"id": tid, "cancelled": cancelled, "status": latest["status"] if latest else "unknown"}

    if name == "workbench_patrol_status":
        return {
            "daemon": _daemon_status(),
            "patrol_logs": DB.get_patrol_logs(limit=int(args.get("limit", 10))),
        }

    raise ValueError(f"Unknown tool: {name}")


def _send(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> None:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue

        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if method == "initialize":
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                },
            })
        elif method == "notifications/initialized":
            continue
        elif method == "ping":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            tname = params.get("name", "")
            targs = params.get("arguments") or {}
            try:
                res = _handle_tool_call(tname, targs)
                _send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                        "isError": False,
                    },
                })
            except Exception as exc:
                _send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Tool error: {exc}"}],
                        "isError": True,
                    },
                })
        elif req_id is not None:
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            })


if __name__ == "__main__":
    main()

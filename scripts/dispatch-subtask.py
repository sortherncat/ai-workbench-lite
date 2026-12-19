#!/usr/bin/env python3
"""Queue a child task in the local Workbench database."""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine.db import TASK_CONTEXT, WorkbenchDB


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent-task-id", default=os.environ.get(TASK_CONTEXT), required=not bool(os.environ.get(TASK_CONTEXT)))
    parser.add_argument("--level", dest="agent_level", choices=("P2", "P3"), type=str.upper)
    parser.add_argument("--worker", dest="worker_id", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--workdir", default=".")
    parser.add_argument("--tier", choices=("L1", "L2"))
    parser.add_argument("--timeout-sec", type=int)
    parser.add_argument("--require-approval", action="store_true")
    parser.add_argument("--depends-on", nargs="*")
    task = vars(parser.parse_args())
    task["tier"] = task["tier"] or ("L2" if task["require_approval"] else "L1")
    try:
        if task["parent_task_id"] == "P0":
            raise ValueError("Use MCP to dispatch a top-level task")
        created = WorkbenchDB().create_task(**task)
    except (ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(1) from None
    created.pop("prompt")
    print(json.dumps({"ok": True, "task": created}, ensure_ascii=False))


if __name__ == "__main__":
    main()

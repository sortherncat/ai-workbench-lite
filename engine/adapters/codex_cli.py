"""Codex non-interactive worker."""

from __future__ import annotations

import json

from .base import BaseAdapter, RunResult


def _parse_output(line: str) -> tuple[str, str] | None:
    try:
        data = json.loads(line)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    kind = data.get("type")
    if kind in ("error", "turn.failed"):
        error = data.get("error")
        return "error", str(data.get("message") or error or "Codex turn failed")
    item = data.get("item")
    if kind == "item.completed" and isinstance(item, dict):
        if item.get("type") == "agent_message" and item.get("text"):
            return "message", str(item["text"])
        if item.get("type"):
            return "step", str(item["type"])
    return None


class CodexCLIAdapter(BaseAdapter):
    async def run(self, *, prompt: str, **task) -> RunResult:
        command = [
            self.cfg.get("binary") or "codex", "exec", "--json", "--ephemeral",
            "--skip-git-repo-check", "--sandbox", self.cfg.get("sandbox_mode") or "workspace-write",
        ]
        if self.cfg.get("model"):
            command.extend(["--model", self.cfg["model"]])
        if self.cfg.get("reasoning_effort"):
            command.extend(["-c", f"model_reasoning_effort={self.cfg['reasoning_effort']}"])
        return await self.run_cli([*command, "--", prompt], parse_output=_parse_output, **task)

"""CodeBuddy non-interactive worker."""

from __future__ import annotations

import json

from .base import BaseAdapter, RunResult


def _parse_output(line: str) -> tuple[str, str] | None:
    try:
        data = json.loads(line)
    except ValueError:
        lowered = line.lower()
        if "authentication required" in lowered or lowered.startswith("error:"):
            return "error", line
        return None
    if not isinstance(data, dict):
        return None
    kind = data.get("type")
    if kind == "result":
        if data.get("is_error") or str(data.get("subtype", "")).startswith("error"):
            return "error", str(data.get("result") or data.get("errors") or "CodeBuddy task failed")
        if isinstance(data.get("result"), str):
            return "message", data["result"]
    if kind == "assistant":
        message = data.get("message") or {}
        if isinstance(message, dict) and isinstance(message.get("content"), list):
            text = "\n".join(str(block["text"]) for block in message["content"]
                             if isinstance(block, dict) and block.get("text"))
            return ("message", text) if text else ("step", "assistant")
    return None


class CodeBuddyCLIAdapter(BaseAdapter):
    async def run(self, *, prompt: str, **task) -> RunResult:
        command = [
            self.cfg.get("binary") or "codebuddy", "--print", "--output-format", "stream-json",
            "--no-session-persistence", "--permission-mode", self.cfg.get("permission_mode") or "acceptEdits",
        ]
        if self.cfg.get("model"):
            command.extend(["--model", self.cfg["model"]])
        return await self.run_cli([*command, "--", prompt], parse_output=_parse_output, **task)

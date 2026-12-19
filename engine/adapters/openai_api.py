"""OpenAI-compatible chat completions worker."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from ..config import get_setting
from .base import BaseAdapter, EventCallback, PidCallback, RunResult


class OpenAIAPIAdapter(BaseAdapter):
    async def run(self, *, task_id: str, prompt: str, workdir: str, log_path: Path,
                  timeout_sec: int, on_event: EventCallback, on_pid: PidCallback) -> RunResult:
        base_url = (self.cfg.get("base_url") or "").rstrip("/")
        model = self.cfg.get("model") or get_setting(self.cfg.get("model_env", ""))
        key_name = self.cfg.get("api_key_env", "")
        key = get_setting(key_name)
        if urlsplit(base_url).scheme not in ("https", "http") or not model:
            return RunResult(False, -1, error="Configure the worker base_url and model")
        if key_name and not key:
            return RunResult(False, -1, error=f"Missing provider setting {key_name}")

        request = Request(
            f"{base_url}/chat/completions",
            data=json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}]}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if key:
            request.add_unredirected_header("Authorization", f"Bearer {key}")

        def complete() -> str:
            with urlopen(request, timeout=timeout_sec) as response:
                data = json.loads(response.read(4 * 1024 * 1024))
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("Missing completion text")
            return content

        on_event("status", f"Requesting completion from {model}")
        try:
            content = await asyncio.wait_for(asyncio.to_thread(complete), timeout=timeout_sec)
        except HTTPError as exc:
            return RunResult(False, exc.code, error=f"Provider returned HTTP {exc.code}")
        except (asyncio.TimeoutError, TimeoutError):
            return RunResult(False, -1, error="Provider request timed out", timed_out=True)
        except URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                return RunResult(False, -1, error="Provider request timed out", timed_out=True)
            return RunResult(False, -1, error="Provider connection failed")
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return RunResult(False, -1, error="Invalid provider response")

        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as log:
            log.write(content + "\n")
        on_event("message", content[:4000])
        return RunResult(True, 0, content[:4000])

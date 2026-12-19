"""Portable paths, model settings, and provider credentials."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

DEFAULT_ROOT = Path(__file__).resolve().parent.parent
DEFAULTS = {
    "max_concurrency": 2,
    "default_timeout_sec": 600,
    "stall_timeout_sec": 300,
    "patrol_interval_sec": 30,
    "dashboard_host": "127.0.0.1",
    "dashboard_port": 8765,
}
CLI_BINARIES = {"codex_cli": "codex", "codebuddy_cli": "codebuddy"}


def get_workbench_root() -> Path:
    return Path(os.environ.get("AI_WORKBENCH_ROOT") or DEFAULT_ROOT).expanduser().resolve()


def get_config_path() -> Path:
    return get_workbench_root() / "config" / "models.yaml"


def load_secrets() -> dict[str, str]:
    path = get_workbench_root() / "config" / "secrets.env"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return {}

    values = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.removeprefix("export ").partition("=")
        key, value = key.strip(), value.strip()
        if separator and key.isascii() and key.isidentifier():
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            values[key] = value
    return values


def get_setting(name: str) -> str:
    if not name:
        return ""
    if name in os.environ:
        return os.environ[name]
    return load_secrets().get(name, "")


def load_config() -> dict[str, Any]:
    path = get_config_path()
    if not path.is_file():
        path = DEFAULT_ROOT / "config" / "models.example.yaml"
    source = path.read_text(encoding="utf-8")
    try:
        config = json.loads(source)
    except json.JSONDecodeError:
        try:
            import yaml
        except ImportError:
            raise ValueError("Use the JSON-compatible YAML format in models.example.yaml, or install PyYAML.") from None
        config = yaml.safe_load(source)

    if not isinstance(config, dict):
        raise ValueError("Model config must contain a mapping")
    defaults = config.get("defaults", {})
    workers = config.get("workers", {})
    if not isinstance(defaults, dict) or not isinstance(workers, dict):
        raise ValueError("defaults and workers must contain mappings")
    for name, worker in workers.items():
        if not isinstance(worker, dict) or worker.get("adapter") not in (*CLI_BINARIES, "openai_api"):
            raise ValueError(f"Invalid adapter configuration for worker {name}")
    return {"defaults": {**DEFAULTS, **defaults}, "workers": workers}


def get_worker_config(worker_id: str) -> dict[str, Any]:
    return {"id": worker_id, **load_config()["workers"][worker_id]}


def list_workers(include_disabled: bool = False) -> list[dict[str, Any]]:
    result = []
    for worker_id, cfg in load_config()["workers"].items():
        enabled = bool(cfg.get("enabled", True))
        if not enabled and not include_disabled:
            continue
        adapter = cfg["adapter"]
        model = cfg.get("model") or get_setting(cfg.get("model_env", ""))
        worker = {"id": worker_id, "adapter": adapter, "model": model, "enabled": enabled}
        if adapter in CLI_BINARIES:
            worker["binary_exists"] = bool(shutil.which(cfg.get("binary") or CLI_BINARIES[adapter]))
        else:
            worker["api_key_configured"] = bool(get_setting(cfg.get("api_key_env", "")))
        result.append(worker)
    return result

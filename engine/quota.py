"""Public balance and optional local quota observations."""

from __future__ import annotations

import json
import math
import shutil
import sqlite3
import subprocess
import time
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .config import get_setting
from .db import WorkbenchDB

CACHE_TTL = 60
AGY_LABELS = {
    "gemini-5h": "Gemini · 5h",
    "gemini-weekly": "Gemini · 周",
    "3p-5h": "Antigravity · 5h",
    "3p-weekly": "Antigravity · 周",
}
_CACHE_LOCK = Lock()
_cached: dict | None = None
_cached_at = 0.0


def _deepseek_balance() -> dict:
    balance = {"available": None, "balances": []}
    try:
        key = get_setting("DEEPSEEK_API_KEY")
        if not key:
            return {**balance, "error": "未配置 DeepSeek API 密钥"}
        request = Request("https://api.deepseek.com/user/balance", method="GET")
        request.add_unredirected_header("Authorization", f"Bearer {key}")
        with urlopen(request, timeout=4) as response:
            payload = json.loads(response.read(64 * 1024))
        available = payload["is_available"]
        if not isinstance(available, bool) or not isinstance(payload["balance_infos"], list):
            raise ValueError("Invalid balance response")
        balance["available"] = available
        for item in payload["balance_infos"]:
            currency = item["currency"]
            if currency not in ("CNY", "USD"):
                continue
            amounts = {}
            for name in ("total_balance", "granted_balance", "topped_up_balance"):
                amount = Decimal(item[name])
                if not amount.is_finite():
                    raise ValueError("Invalid amount")
                amounts[name] = str(amount)
            balance["balances"].append({"currency": currency, **amounts})
    except HTTPError as exc:
        return {**balance, "error": f"余额查询 HTTP {exc.code}"}
    except (OSError, URLError):
        return {**balance, "error": "余额查询暂时不可用"}
    except (ValueError, TypeError, KeyError, InvalidOperation):
        return {**balance, "error": "余额响应格式异常"}
    return balance


def _percent(value, *, scale: float = 1) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value) * scale
    except (TypeError, ValueError, OverflowError):
        return None
    return round(min(100, max(0, number)), 1) if math.isfinite(number) else None


def _reset_time(value) -> str | None:
    try:
        if isinstance(value, str):
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        elif type(value) in (int, float) and value > 0:
            dt = datetime.fromtimestamp(value / 1000 if value > 1e11 else value, timezone.utc)
        else:
            return None
        return dt.isoformat()
    except (ValueError, OverflowError, OSError):
        return None


def _from_agy() -> dict[str, tuple[float, str | None]]:
    binary = shutil.which("agy")
    if not binary:
        return {}
    try:
        proc = subprocess.run([binary, "usage", "--json"], capture_output=True, timeout=4, check=True)
        groups = json.loads(proc.stdout)["command"]["data"]["groups"]
        if not isinstance(groups, list):
            return {}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        return {}

    metrics = {}
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("buckets"), list):
            continue
        name = str(group.get("name") or "").lower()
        prefix = "gemini" if "gemini" in name else ("3p" if any(part in name for part in ("claude", "gpt", "3p")) else "")
        for bucket in group["buckets"]:
            if not isinstance(bucket, dict):
                continue
            metric = str(bucket.get("id") or "").lower()
            if metric not in AGY_LABELS:
                metric = f"{prefix}-{bucket.get('window', '')}".lower()
            remaining = _percent(bucket.get("remaining_fraction"), scale=100)
            if metric in AGY_LABELS and remaining is not None:
                metrics[metric] = (remaining, _reset_time(bucket.get("reset_time")))
    return metrics


def _read_metrics(filename: str, query: str, table: str, columns: set[str]) -> list[tuple]:
    try:
        base = Path.home() / ".cockpit_tools"
        path = base / filename
        if not path.is_file():
            return []

        def authorize(action, source_table, column, _database, _context):
            if action == sqlite3.SQLITE_SELECT:
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_READ and source_table == table and column in columns:
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True, timeout=1)) as conn:
            conn.set_authorizer(authorize)
            return conn.execute(query).fetchall()
    except (OSError, RuntimeError, sqlite3.Error):
        return []


def _quota_rows() -> list[dict]:
    metrics = _from_agy()
    if set(AGY_LABELS) - metrics.keys():
        observations = _read_metrics(
            "platform-quota-history-v1.sqlite",
            """SELECT metric, remaining, reset_at FROM quota_observations
               WHERE platform = 'antigravity' AND metric IN ('gemini-5h', 'gemini-weekly', '3p-5h', '3p-weekly')
               ORDER BY observed_at DESC LIMIT 32""",
            "quota_observations", {"metric", "remaining", "reset_at", "platform", "observed_at"},
        )
        for metric, value, reset_at in observations:
            percent = _percent(value)
            if percent is not None:
                metrics.setdefault(metric, (percent, _reset_time(reset_at)))

    codex = _read_metrics(
        "codex-quota-history-v1.sqlite",
        "SELECT short_remaining, weekly_remaining FROM quota_samples ORDER BY observed_at DESC LIMIT 1",
        "quota_samples", {"short_remaining", "weekly_remaining", "observed_at"},
    )
    rows = []
    for metric, label in AGY_LABELS.items():
        if metric in metrics:
            percent, reset_at = metrics[metric]
            rows.append({"id": metric, "label": label, "remaining_percent": percent, "reset_at": reset_at})
    if codex:
        for metric, label, value in zip(("codex-5h", "codex-weekly"), ("Codex · 5h", "Codex · 周"), codex[0]):
            percent = _percent(value)
            if percent is not None:
                rows.append({"id": metric, "label": label, "remaining_percent": percent})
    return rows


def get_quota_snapshot(force_refresh: bool = False, *, db: WorkbenchDB | None = None) -> dict:
    global _cached, _cached_at
    with _CACHE_LOCK:
        if force_refresh or _cached is None or time.monotonic() - _cached_at >= CACHE_TTL:
            balance = _deepseek_balance()
            rows = _quota_rows()
            for item in balance["balances"]:
                currency = item["currency"]
                rows.append({"id": f"deepseek-{currency.lower()}", "label": f"DeepSeek · {currency}",
                             "detail": item["total_balance"]})
            low_balance = balance["available"] is False
            low_quota = any(row.get("remaining_percent", 100) <= 10 for row in rows)
            _cached = {"deepseek": balance, "rows": rows, "alert": low_balance or low_quota,
                       "updated_at": time.time()}
            _cached_at = time.monotonic()
        return {**_cached, "running_tasks": db.count_running() if db is not None else 0}

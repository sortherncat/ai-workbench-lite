"""Available worker adapters."""

from .base import BaseAdapter
from .codebuddy_cli import CodeBuddyCLIAdapter
from .codex_cli import CodexCLIAdapter
from .openai_api import OpenAIAPIAdapter

ADAPTERS = {
    "codex_cli": CodexCLIAdapter,
    "codebuddy_cli": CodeBuddyCLIAdapter,
    "openai_api": OpenAIAPIAdapter,
}


def build_adapter(worker_cfg: dict) -> BaseAdapter:
    return ADAPTERS[worker_cfg["adapter"]](worker_cfg)

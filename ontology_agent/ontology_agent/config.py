"""Runtime paths, preferences and memory-only credential resolution."""
from __future__ import annotations

import getpass
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .llm import LLMError

DEFAULT_PROVIDER = "aliyun"
DEFAULT_MODEL = "deepseek-v4.1-flash"
PREFS = Path.home() / "Library/Application Support/OntologyStudio/preferences.json"


@dataclass(frozen=True)
class RuntimePaths:
    package_dir: Path
    project_root: Path
    results: Path
    cache: Path
    benchmarks: Path


def get_paths(
    *,
    package_dir: Path | None = None,
    working_dir: Path | None = None,
) -> RuntimePaths:
    package = (package_dir or Path(__file__).resolve().parent).resolve()
    source_root = package.parent
    checkout_root = source_root.parent
    checkout = source_root.name == "ontology_agent" and (checkout_root / "pyproject.toml").is_file()
    default_root = checkout_root if checkout else (working_dir or Path.cwd())
    root = Path(os.environ.get("ONTOLOGY_AGENT_PROJECT_ROOT", default_root)).expanduser().resolve()
    results = Path(os.environ.get("ONTOLOGY_AGENT_RESULTS_DIR", root / "api-results")).expanduser().resolve()
    default_cache = source_root / ".cache" if checkout and root == checkout_root else root / ".cache/ontology_agent"
    cache = Path(os.environ.get("ONTOLOGY_AGENT_CACHE_DIR", default_cache)).expanduser().resolve()
    return RuntimePaths(package, root, results, cache, package / "benchmarks")


def read_preferences() -> dict:
    if PREFS.exists():
        return json.loads(PREFS.read_text(encoding="utf-8"))
    return {"provider": DEFAULT_PROVIDER, "model": DEFAULT_MODEL}


def read_prefs() -> tuple[str, str]:
    prefs = read_preferences()
    return prefs.get("provider", DEFAULT_PROVIDER), prefs.get("model", DEFAULT_MODEL)


def get_api_key(provider: str | None = None) -> tuple[str, str]:
    """Resolve env -> macOS Keychain -> interactive prompt without persisting secrets."""
    if provider == "aliyun" and os.environ.get("DASHSCOPE_API_KEY"):
        return os.environ["DASHSCOPE_API_KEY"], "环境变量 DASHSCOPE_API_KEY"
    if os.environ.get("ONTOGPT_API_KEY"):
        return os.environ["ONTOGPT_API_KEY"], "环境变量 ONTOGPT_API_KEY"
    if provider is None and os.environ.get("DASHSCOPE_API_KEY"):
        return os.environ["DASHSCOPE_API_KEY"], "环境变量 DASHSCOPE_API_KEY"
    service = os.environ.get("ONTOGPT_KEYCHAIN_SERVICE", "local.ontogpt-webapp")
    try:
        result = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-a", "default", "-w"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip(), f"macOS 钥匙串（{service}）"
    except (OSError, subprocess.TimeoutExpired):
        pass
    if not sys.stdin.isatty():
        raise LLMError("没有可用密钥（环境变量/钥匙串都没读到），且当前不是交互式终端无法输入。")
    key = getpass.getpass("请输入 API Key（不显示、不保存）：").strip()
    if not key:
        raise LLMError("未输入密钥。")
    return key, "交互输入（仅本次进程）"

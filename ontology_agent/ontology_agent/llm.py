"""Layer 3 — Model Transport, Memory-Only Credentials (Aliyun DashScope / BIT / DeepSeek), and Offline Replay."""
from __future__ import annotations

# === Multi-Provider LLMClient (Aliyun DashScope / BIT MaaS / DeepSeek) ===
import hashlib
import http.client
import json
import os
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

PROVIDERS = {
    "qianwen": {
        "base_url": "https://maas.qianwenaiapi.com/compatible-mode/v1",
        "thinking": "enable_thinking_false",
    },
    "aliyun": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "thinking": "enable_thinking_false",
    },
    "bit": {
        "base_url": "https://maas.bit.edu.cn/v1",
        "thinking": "provider-default",
    },
    "deepseek": {
        "base_url": "https://api.deepseek.com",
        "thinking": "disabled",
    },
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def make_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)


class LLMError(RuntimeError):
    """User-facing LLM error without exposing credentials."""


def redact_secrets(text: str, secret: str | None) -> str:
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


class LLMClient:
    def __init__(
        self,
        provider: str,
        model: str,
        api_key: str,
        cache_dir: Path | None = None,
        use_cache: bool = True,
    ):
        if provider not in PROVIDERS:
            raise LLMError(f"未知平台 {provider}，只支持 {'/'.join(PROVIDERS)}")
        self.provider = provider
        self.base_url = PROVIDERS[provider]["base_url"]
        self.model = model
        self.api_key = api_key
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.use_cache = use_cache
        if self.cache_dir and self.use_cache:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.last_served_model: str | None = None

    def _cache_path(self, payload: dict) -> Path:
        key = json.dumps(
            {"base_url": self.base_url, "model": self.model, "payload": payload},
            ensure_ascii=False,
            sort_keys=True,
        )
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        assert self.cache_dir is not None
        return self.cache_dir / f"{digest}.json"

    def complete(
        self, prompt: str, max_tokens: int = 16384, temperature: float = 0.1
    ) -> tuple[str, dict]:
        payload: dict = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        thinking_mode = PROVIDERS[self.provider]["thinking"]
        if thinking_mode == "disabled":
            payload["thinking"] = {"type": "disabled"}
        elif thinking_mode == "enable_thinking_false":
            payload["enable_thinking"] = False

        meta: dict = {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }

        cache_file = self._cache_path(payload) if self.use_cache and self.cache_dir is not None else None
        if cache_file is not None:
            prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
            except (FileNotFoundError, ValueError, RecursionError):
                cached = None
            if (isinstance(cached, dict) and isinstance(cached.get("content"), str)
                    and cached["content"].strip() and isinstance(cached.get("served_model"), str)
                    and cached.get("prompt_sha256") == prompt_hash):
                self.last_served_model = cached["served_model"]
                meta["cache_hit"] = True
                meta["served_model"] = self.last_served_model
                return cached["content"], meta

        response = self._post_chat(payload)
        content = self._answer(response)
        served = response.get("model")
        if not isinstance(served, str):
            served = self.model
        self.last_served_model = served
        meta["cache_hit"] = False
        meta["served_model"] = served
        meta["usage"] = response.get("usage", {})

        if cache_file is not None:
            entry = {
                "content": redact_secrets(content, self.api_key),
                "served_model": redact_secrets(served, self.api_key),
                "prompt_sha256": prompt_hash,
            }
            tmp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache_file.parent, delete=False)
            try:
                with tmp:
                    json.dump(entry, tmp, ensure_ascii=False, indent=2)
                os.replace(tmp.name, cache_file)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        return content, meta

    def complete_messages(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.1,
    ) -> dict:
        """Multi-turn chat completion returning the raw assistant message dict (supports tool_calls)."""
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
        thinking_mode = PROVIDERS[self.provider]["thinking"]
        if thinking_mode == "disabled":
            payload["thinking"] = {"type": "disabled"}
        elif thinking_mode == "enable_thinking_false":
            payload["enable_thinking"] = False
        response = self._post_chat(payload)
        if not isinstance(response, dict) or not response.get("choices"):
            raise LLMError("响应结构异常（无 choices）。")
        msg = response["choices"][0].get("message") or {}
        return {
            "role": msg.get("role", "assistant"),
            "content": msg.get("content") or "",
            "tool_calls": msg.get("tool_calls") or [],
            "usage": response.get("usage", {}),
            "served_model": response.get("model", self.model),
        }

    def _post_chat(self, payload: dict, *, max_transport_retries: int = 3) -> dict:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        backoff_secs = (2.0, 5.0)
        last_err: Exception | None = None
        for attempt in range(1, max(1, max_transport_retries) + 1):
            request = urllib.request.Request(
                self.base_url + "/chat/completions",
                data=body,
                headers={
                    "Authorization": "Bearer " + self.api_key,
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            try:
                with make_opener().open(request, timeout=300) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code in {429, 502, 503, 504} and attempt < max_transport_retries:
                    time.sleep(backoff_secs[min(attempt - 1, len(backoff_secs) - 1)])
                    last_err = e
                    continue
                raise LLMError(
                    f"API HTTP {e.code}：请核对密钥授权、模型名和配额；"
                    "未打印响应体以避免泄露凭证。"
                ) from None
            except (urllib.error.URLError, http.client.IncompleteRead, http.client.HTTPException, TimeoutError, OSError) as e:
                last_err = e
                if attempt < max_transport_retries:
                    time.sleep(backoff_secs[min(attempt - 1, len(backoff_secs) - 1)])
                    continue
                reason = getattr(e, "reason", str(e))
                raise LLMError(
                    f"无法连接 {self.base_url}（{reason}）："
                    "请检查网络/VPN、DNS 或证书。"
                ) from None
        raise LLMError(f"无法连接 {self.base_url}（{last_err}）")

    @staticmethod
    def _answer(response: dict) -> str:
        if not isinstance(response, dict) or "choices" not in response:
            raise LLMError("响应结构异常（无 choices），原始响应不落盘在缓存里。")
        choice = response["choices"][0]
        usage = response.get("usage", {})
        detail = usage.get("completion_tokens_details", {})
        if (
            choice.get("finish_reason") == "length"
            and not choice.get("message", {}).get("content")
            and detail.get("reasoning_tokens", 0)
        ):
            raise LLMError(
                "推理耗尽输出预算，正式回答为空。请确认该通道已关闭思考模式后重试。"
            )
        if choice.get("finish_reason") != "stop":
            raise LLMError("模型未正常结束（可能达到输出上限）。")
        content = choice.get("message", {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise LLMError("模型没有返回正文（不把推理内容当答案）。")
        return content


# === Runtime Paths & Memory-Only Credential Lookup ===
import getpass
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


DEFAULT_PROVIDER = "qianwen"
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


def _macos_keychain_read(service: str, account: str = "default") -> str:
    if sys.platform != "darwin":
        return ""
    try:
        import ctypes as C

        s = C.CDLL("/System/Library/Frameworks/Security.framework/Security")
        s.SecKeychainFindGenericPassword.argtypes = [
            C.c_void_p, C.c_uint32, C.c_char_p, C.c_uint32, C.c_char_p,
            C.POINTER(C.c_uint32), C.POINTER(C.c_void_p), C.POINTER(C.c_void_p),
        ]
        s.SecKeychainFindGenericPassword.restype = C.c_int32
        s.SecKeychainItemFreeContent.argtypes = [C.c_void_p, C.c_void_p]
        s.SecKeychainItemFreeContent.restype = C.c_int32

        svc = service.encode("utf-8")
        acct = account.encode("utf-8")
        pw_len = C.c_uint32()
        pw_data = C.c_void_p()
        status = s.SecKeychainFindGenericPassword(
            None, len(svc), svc, len(acct), acct, C.byref(pw_len), C.byref(pw_data), None
        )
        if status == 0 and pw_data.value:
            try:
                val = C.string_at(pw_data.value, pw_len.value).decode("utf-8", errors="ignore").strip()
                if val:
                    return val
            finally:
                s.SecKeychainItemFreeContent(None, pw_data)
    except Exception:
        pass
    try:
        result = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-a", account, "-w"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def store_provider_key(provider: str, api_key: str, account: str = "default") -> str:
    """Save an API key in macOS Keychain in memory (never in source, argv, or Git)."""
    if sys.platform != "darwin":
        raise LLMError("当前仅支持通过 macOS 钥匙串本地安全保存密钥。")
    import ctypes as C

    service = f"local.ontology-agent.{provider}".encode("utf-8")
    acct = account.encode("utf-8")
    value = api_key.strip().encode("utf-8")
    if not value:
        raise LLMError("密钥不能为空。")

    s = C.CDLL("/System/Library/Frameworks/Security.framework/Security")
    cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    s.SecKeychainFindGenericPassword.argtypes = [
        C.c_void_p, C.c_uint32, C.c_char_p, C.c_uint32, C.c_char_p,
        C.POINTER(C.c_uint32), C.POINTER(C.c_void_p), C.POINTER(C.c_void_p),
    ]
    s.SecKeychainFindGenericPassword.restype = C.c_int32
    s.SecKeychainAddGenericPassword.argtypes = [
        C.c_void_p, C.c_uint32, C.c_char_p, C.c_uint32, C.c_char_p,
        C.c_uint32, C.c_void_p, C.POINTER(C.c_void_p),
    ]
    s.SecKeychainAddGenericPassword.restype = C.c_int32
    s.SecKeychainItemModifyAttributesAndData.argtypes = [
        C.c_void_p, C.c_void_p, C.c_uint32, C.c_void_p,
    ]
    s.SecKeychainItemModifyAttributesAndData.restype = C.c_int32
    cf.CFRelease.argtypes = [C.c_void_p]
    cf.CFRelease.restype = None

    item = C.c_void_p()
    status = s.SecKeychainFindGenericPassword(
        None, len(service), service, len(acct), acct, None, None, C.byref(item)
    )
    if status == -25300:
        res = s.SecKeychainAddGenericPassword(
            None, len(service), service, len(acct), acct, len(value), value, None
        )
    else:
        if status != 0:
            raise LLMError(f"读取钥匙串条目失败（{status}）")
        try:
            res = s.SecKeychainItemModifyAttributesAndData(item, None, len(value), value)
        finally:
            cf.CFRelease(item)
    if res != 0:
        raise LLMError(f"写入 macOS 钥匙串失败（{res}）")
    return service.decode("utf-8")


def get_api_key(provider: str | None = None) -> tuple[str, str]:
    """Resolve env -> macOS Keychain -> interactive prompt without persisting secrets."""
    if os.environ.get("ONTOGPT_API_KEY"):
        return os.environ["ONTOGPT_API_KEY"], "环境变量 ONTOGPT_API_KEY"
    provider = provider or DEFAULT_PROVIDER
    prov_svc = f"local.ontology-agent.{provider}"
    saved = _macos_keychain_read(prov_svc)
    if saved:
        return saved, f"macOS 钥匙串（{prov_svc}）"
    if provider == "aliyun" and os.environ.get("DASHSCOPE_API_KEY"):
        return os.environ["DASHSCOPE_API_KEY"], "环境变量 DASHSCOPE_API_KEY"
    legacy_service = None if provider in ("qianwen", "aliyun") else "local.ontogpt-webapp"
    service = os.environ.get("ONTOGPT_KEYCHAIN_SERVICE", legacy_service)
    if service:
        saved = _macos_keychain_read(service)
        if saved:
            return saved, f"macOS 钥匙串（{service}）"
    if not sys.stdin.isatty():
        raise LLMError("没有可用密钥（环境变量/钥匙串都没读到），且当前不是交互式终端无法输入。")
    key = getpass.getpass("请输入 API Key（不显示、不保存）：").strip()
    if not key:
        raise LLMError("未输入密钥。")
    return key, "交互输入（仅本次进程）"


# === Deterministic FakeLLM Offline Replay ===
import re
from pathlib import Path


STAGE_RE = re.compile(r"\[STAGE:([0-9]+-[a-z]+)\]")


class FakeLLM:
    """Reads pre-recorded stage responses from a directory without network calls.

    File resolution order for ``stage`` (e.g. ``01-cq``, ``03-generate``, ``04-repair``)
    on call count ``n``:
      1. ``<stage>_attempt<n>.json`` / ``.txt``
      2. ``<stage>_round<round>.json`` / ``.txt`` (for 04-repair)
      3. ``<stage>.json`` / ``.txt``
    """

    def __init__(self, fixture_dir: Path):
        self.dir = Path(fixture_dir)
        self.counters: dict[str, int] = {}
        self.repair_round = 0
        self.last_served_model = "fake-palantir-model"

    def complete(self, prompt: str, **_kw) -> tuple[str, dict]:
        m = STAGE_RE.search(prompt)
        if not m:
            raise LLMError("FakeLLM 无法从 prompt 中识别 [STAGE:...] 标记")
        stage = m.group(1)
        if stage == "04-repair":
            # Detect a new repair round if previous error feedback isn't appended
            if "上次输出" not in prompt:
                self.repair_round += 1
        n = self.counters.get(stage, 0) + 1
        self.counters[stage] = n

        candidates: list[str] = [f"{stage}_attempt{n}"]
        if stage == "04-repair":
            candidates.append(f"{stage}-{self.repair_round}_attempt{n}")
            candidates.append(f"{stage}-{self.repair_round}")
        candidates.append(stage)

        for stem in candidates:
            for ext in (".json", ".txt"):
                path = self.dir / f"{stem}{ext}"
                if path.exists():
                    return path.read_text(encoding="utf-8"), {
                        "cache_hit": False,
                        "served_model": "fake-palantir-model",
                        "usage": {"total_tokens": 0},
                    }
        raise LLMError(f"FakeLLM 缺少阶段 {stage} 的响应文件（目录：{self.dir}，尝试：{candidates}）")

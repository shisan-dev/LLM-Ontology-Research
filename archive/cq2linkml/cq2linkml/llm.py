"""双通道 LLM 客户端：北理 MaaS / DeepSeek 官方。

设计沿用 api-ontology/run.py 已验证的经验：
  - urllib + ProxyHandler({})：本机代理会导致 SSLEOFError，直连校园网可达
  - NoRedirect：Authorization 头绝不转发到别的地址
  - 不自动重试：失败立刻报错，避免重复计费；重试由上层"回喂重试"语义控制
  - DeepSeek 官方通道显式关思考模式（thinking disabled），否则
    reasoning_tokens 吃满 8192 预算、content 为空
新增（相对 run.py）：
  - SHA256 磁盘缓存：同一 (base_url, model, payload) 不重复调用、不重复计费
  - 密钥不经过本模块：由 cli.py 三级获取后仅传入内存
"""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
from pathlib import Path

PROVIDERS = {
    "bit": {
        "base_url": "https://maas.bit.edu.cn/v1",
        "thinking": "provider-default",  # MaaS 端由 answer() 检测兜底
    },
    "deepseek": {
        "base_url": "https://api.deepseek.com",
        "thinking": "disabled",
    },
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward an Authorization header to another location.


def make_opener():
    # Campus-reachable endpoints break via local proxies; bypass all proxies.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)


class LLMError(RuntimeError):
    """调用失败，message 面向用户、不含密钥。"""


class LLMClient:
    def __init__(self, provider: str, model: str, api_key: str,
                 cache_dir: Path | None = None, use_cache: bool = True):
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
        # 北理 MaaS 会把请求的模型名重映射成内部名，记录实际返回名
        self.last_served_model: str | None = None

    # ---------- 缓存 ----------
    def _cache_path(self, payload: dict) -> Path:
        key = json.dumps({"base_url": self.base_url, "model": self.model,
                          "payload": payload}, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    # ---------- 调用 ----------
    def complete(self, prompt: str, max_tokens: int = 8192,
                temperature: float = 0.1) -> tuple[str, dict]:
        """返回 (模型正文, 元信息)。元信息含 cache_hit / served_model 等。"""
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if PROVIDERS[self.provider]["thinking"] == "disabled":
            # DeepSeek 官方：显式关闭思考模式，避免 reasoning_tokens 吃满预算
            payload["thinking"] = {"type": "disabled"}

        meta: dict = {"provider": self.provider, "model": self.model,
                       "base_url": self.base_url, "max_tokens": max_tokens,
                       "temperature": temperature}

        cache_file = self._cache_path(payload)
        if self.use_cache and cache_file.exists():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            self.last_served_model = cached.get("served_model")
            meta["cache_hit"] = True
            meta["served_model"] = cached.get("served_model")
            return cached["content"], meta

        request = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": "Bearer " + self.api_key,
                     "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with make_opener().open(request, timeout=300) as r:
                response = json.load(r)
        except urllib.error.HTTPError as e:
            raise LLMError(
                f"API HTTP {e.code}：请核对密钥授权、模型名和配额；"
                "未打印响应体以避免泄露凭证。") from None
        except urllib.error.URLError as e:
            raise LLMError(
                f"无法连接 {self.base_url}（{e.reason}）："
                "请检查校园网/VPN、DNS 或证书。") from None

        content = self._answer(response)
        served = response.get("model", self.model)
        self.last_served_model = served
        meta["cache_hit"] = False
        meta["served_model"] = served
        meta["usage"] = response.get("usage", {})

        if self.use_cache and cache_file is not None and self.cache_dir:
            cache_file.write_text(
                json.dumps({"content": content, "served_model": served,
                            "prompt_sha256": hashlib.sha256(
                                prompt.encode("utf-8")).hexdigest()},
                           ensure_ascii=False, indent=2),
                encoding="utf-8")
        return content, meta

    # ---------- 响应体检（沿用 run.py 的 answer() 经验）----------
    @staticmethod
    def _answer(response: dict) -> str:
        if not isinstance(response, dict) or "choices" not in response:
            raise LLMError("响应结构异常（无 choices），原始响应不落盘在缓存里。")
        choice = response["choices"][0]
        usage = response.get("usage", {})
        detail = usage.get("completion_tokens_details", {})
        if (choice.get("finish_reason") == "length"
                and not choice.get("message", {}).get("content")
                and detail.get("reasoning_tokens", 0)):
            raise LLMError(
                "推理耗尽输出预算，正式回答为空。"
                "请确认该通道已关闭思考模式后重试。")
        if choice.get("finish_reason") != "stop":
            raise LLMError("模型未正常结束（可能达到输出上限）。")
        content = choice.get("message", {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise LLMError("模型没有返回正文（不把推理内容当答案）。")
        return content

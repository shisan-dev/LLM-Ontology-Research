"""Dual-channel LLM client (BIT MaaS / DeepSeek) with SHA-256 disk cache."""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
from pathlib import Path

PROVIDERS = {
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
        self, prompt: str, max_tokens: int = 8192, temperature: float = 0.1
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

        if self.use_cache and self.cache_dir is not None:
            cache_file = self._cache_path(payload)
            if cache_file.exists():
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                self.last_served_model = cached.get("served_model")
                meta["cache_hit"] = True
                meta["served_model"] = cached.get("served_model")
                return cached["content"], meta
        else:
            cache_file = None

        response = self._post_chat(payload)
        content = self._answer(response)
        served = response.get("model", self.model)
        self.last_served_model = served
        meta["cache_hit"] = False
        meta["served_model"] = served
        meta["usage"] = response.get("usage", {})

        if self.use_cache and cache_file is not None and self.cache_dir is not None:
            cache_file.write_text(
                json.dumps(
                    {
                        "content": content,
                        "served_model": served,
                        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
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

    def _post_chat(self, payload: dict) -> dict:
        request = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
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
            raise LLMError(
                f"API HTTP {e.code}：请核对密钥授权、模型名和配额；"
                "未打印响应体以避免泄露凭证。"
            ) from None
        except urllib.error.URLError as e:
            raise LLMError(
                f"无法连接 {self.base_url}（{e.reason}）："
                "请检查网络/VPN、DNS 或证书。"
            ) from None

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

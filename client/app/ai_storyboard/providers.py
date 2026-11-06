"""Thin OpenAI-compatible chat/image clients, stdlib-only (urllib), same
style as app.license.client.

Bring-your-own-key: nothing here talks to any server of ours. The API key
is the user's own, entered via app.ui.ai_config_dialog and stored only in
app.ai_storyboard.config's local file -- it is sent to exactly one place,
the provider's own HTTPS API, as an Authorization header.
"""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request

VOLCENGINE_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEEPSEEK_BASE_URL = "https://api.deepseek.com"

PROVIDER_BASE_URLS = {
    "volcengine": VOLCENGINE_BASE_URL,
    "deepseek": DEEPSEEK_BASE_URL,
}


class ProviderError(Exception):
    pass


class ChatClient:
    """OpenAI-compatible /chat/completions client. Volcengine Ark and
    DeepSeek both speak this dialect, so one implementation covers both --
    only base_url/model/key differ."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: int = 60):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def complete(self, system: str, user: str) -> str:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        payload = self._post("/chat/completions", body)
        try:
            return payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(f"接口响应格式异常：{payload}") from e

    def _post(self, path: str, body: dict) -> dict:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + path,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="ignore")
            raise ProviderError(f"接口返回错误（{e.code}）：{detail[:300]}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ProviderError(f"无法连接 AI 接口：{e}") from e
        except json.JSONDecodeError as e:
            raise ProviderError(f"接口响应不是合法 JSON：{e}") from e


def make_chat_client(provider: str, api_key: str, model: str) -> ChatClient:
    base = PROVIDER_BASE_URLS.get(provider)
    if base is None:
        raise ValueError(f"unknown provider {provider!r}, expected one of {list(PROVIDER_BASE_URLS)}")
    return ChatClient(base, api_key, model)


class VolcengineImageClient:
    """Image generation is currently Volcengine-only (DeepSeek's API is
    text-only), so this isn't generalized across providers like ChatClient
    is."""

    def __init__(self, api_key: str, model: str, timeout: int = 60):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def generate(self, prompt: str, size: str = "1024x1024") -> bytes:
        body = {"model": self.model, "prompt": prompt, "size": size, "response_format": "b64_json"}
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            VOLCENGINE_BASE_URL + "/images/generations",
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="ignore")
            raise ProviderError(f"图片生成接口返回错误（{e.code}）：{detail[:300]}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ProviderError(f"无法连接图片生成接口：{e}") from e

        try:
            b64 = payload["data"][0]["b64_json"]
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(f"图片生成响应格式异常：{payload}") from e
        return base64.b64decode(b64)

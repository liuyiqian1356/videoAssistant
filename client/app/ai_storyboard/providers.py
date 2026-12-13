"""API clients shared by text generation, frame understanding and posters."""
from __future__ import annotations

import base64
import copy
import io
import socket
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image

VOLCENGINE_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
PROVIDER_BASE_URLS = {
    "volcengine": VOLCENGINE_BASE_URL,
    "deepseek": DEEPSEEK_BASE_URL,
    "openai": "https://api.openai.com/v1",
    "minimax": "https://api.minimax.cn/v1",
}


class ProviderError(Exception):
    def __init__(self,message,*,retryable=True,status=None):
        super().__init__(message);self.retryable=retryable;self.status=status


def read_response(response,limit,deadline):
    """Bound total response time even when a server keeps trickling bytes."""
    if not isinstance(response,http.client.HTTPResponse):return response.read(limit+1)
    chunks=[];received=0
    while True:
        remaining=deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('请求总时长超过上限')
        sock=getattr(getattr(response.fp,'raw',None),'_sock',None)
        if sock is not None:sock.settimeout(remaining)
        chunk=response.read1(min(65536,limit+1-received))
        if not chunk:break
        chunks.append(chunk);received+=len(chunk)
        if received>limit:break
    return b''.join(chunks)


def image_data_url(path, *, max_side=1024, quality=82):
    with Image.open(path) as original:
        image = original.convert("RGB")
        image.thumbnail((max_side, max_side))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def validate_base_url(url):
    parsed = urllib.parse.urlsplit(url)
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if (parsed.scheme != "https" and not (local and parsed.scheme == "http")) or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ProviderError("Base URL 需为 HTTPS 地址，本机调试可使用 HTTP")
    return url.rstrip("/")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def list_models(base_url, api_key):
    """Read account-visible models without making a generation request."""
    req = urllib.request.Request(validate_base_url(base_url) + "/models",
                                 headers={"Authorization": f"Bearer {api_key.strip()}"})
    try:
        deadline=time.monotonic()+20
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=20) as response:
            raw=read_response(response,4*1024*1024,deadline)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError()
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise ValueError()
        return [item for item in data["data"] if isinstance(item, dict)
                and isinstance(item.get("id"), str) and item["id"].strip()]
    except urllib.error.HTTPError as exc:
        raise ProviderError(f"获取模型失败（{exc.code}），请检查 Key 和模型列表权限；也可在高级设置中指定模型") from exc
    except (OSError, ValueError) as exc:
        raise ProviderError("暂时无法获取模型列表，请重试或在高级设置中指定模型") from exc


def model_choices(models, kind):
    """Prefer declared modalities; names are only hints when metadata is absent.

    A listing never proves that generation is enabled for this account.
    Unknown models remain accessible via the custom-model advanced controls.
    """
    result = set()
    for item in models:
        status=str(item.get('status','')).lower()
        if status and status not in {'published','active','available','enabled','ready'}:continue
        if item.get('enabled') is False or item.get('available') is False:continue
        supported=item.get('api_supported')
        if isinstance(supported,dict):
            routes=('images/generations',) if kind=='image' else ('chat/completions','responses')
            if not any(supported.get(route) for route in routes):continue
        identifier = item["id"].strip()
        name = (identifier + " " + str(item.get("name", ""))).lower()
        modalities = item.get("modalities")
        modalities = modalities if isinstance(modalities, dict) else item
        inputs = modalities.get("input_modalities")
        outputs = modalities.get("output_modalities")
        if isinstance(inputs, list) and isinstance(outputs, list):
            matches = {"text": "text" in outputs, "image": "image" in outputs,
                       "vision": "image" in inputs and "text" in outputs}[kind]
        else:
            image = any(term in name for term in ("gpt-image", "dall-e", "seedream", "image-generation", "image-01", "h3-image"))
            other = any(term in name for term in ("embedding", "whisper", "tts", "transcribe", "audio", "realtime", "moderation", "seedance", "sora", "3d", "translation", "router"))
            matches = {"text": not image and not other,
                       "image": image,
                       "vision": not image and not other and any(term in name for term in
                           ("vision", "-vl", "gpt-4o", "gpt-4.1", "gpt-5", "gpt-6", "seed-1.6", "seed-1-6", "seed-2", "seed-2.1", "deepseek-flash", "deepseek-v4-1", "minimax-m3", "minimax-m4"))}[kind]
        if matches:
            result.add(identifier)
    return sorted(result)



def valid_model_identifier(provider, model, base_url=""):
    """Ark display names are not Model IDs; custom proxy IDs remain supported."""
    try:
        host = urllib.parse.urlsplit(base_url or PROVIDER_BASE_URLS.get(provider, "")).hostname or ""
    except ValueError:
        host = ""  # Keep the configuration form usable; URL validation reports this separately.
    if provider == "volcengine" and host.startswith("ark.") and host.endswith(".volces.com"):
        return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]*", model))
    return bool(model and not any(c in model for c in "\r\n"))


def validate_model_identifier(provider, model, base_url=""):
    if not valid_model_identifier(provider, model, base_url):
        raise ProviderError(f"“{model[:60]}”不是有效的模型 ID，请选择 Model ID 或填写 ep- 开头的 Endpoint ID，不能使用“豆包”等显示名称")

class ChatClient:
    def __init__(self, base_url, api_key, model, timeout=120, *, protocol="chat",
                 attempts=1, disable_thinking=False):
        self.base_url = validate_base_url(base_url)
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.protocol = protocol
        self.attempts = attempts
        self.disable_thinking = disable_thinking

    def complete(self, system, user):
        if self.protocol == "responses":
            payload = self._post("/responses", {
                "model": self.model, "instructions": system,
                "input": user, "store": False,
            })
            text = "\n".join(
                part.get("text", "")
                for item in payload.get("output", []) if item.get("type") == "message"
                for part in item.get("content", []) if part.get("type") == "output_text"
            )
        else:
            body = {"model": self.model, "messages": [
                {"role": "system", "content": system}, {"role": "user", "content": user},
            ]}
            if self.disable_thinking:
                body["thinking"] = {"type": "disabled"}
            payload = self._post("/chat/completions", body)
            try:
                text = payload["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError) as exc:
                raise ProviderError("文字接口返回格式异常") from exc
        if not isinstance(text, str) or not text.strip():
            raise ProviderError("模型未返回有效文字")
        return text

    def describe(self, system, prompt, frames):
        if self.protocol == "responses":
            content = [{"type": "input_text", "text": prompt}]
            content.extend({"type": "input_image", "image_url": image_data_url(path)} for path in frames)
            return self.complete(system, [{"role": "user", "content": content}])
        content = [{"type": "text", "text": prompt}]
        content.extend({"type": "image_url", "image_url": {"url": image_data_url(path,max_side=getattr(self,"vision_max_side",1024),quality=getattr(self,"vision_quality",82))}} for path in frames)
        return self.complete(system, content)

    def describe_once(self, system, prompt, frames):
        # The caller owns semantic retries, including JSON parsing. Avoid 4 x 3 requests.
        single = copy.copy(self)
        single.attempts = 1
        return single.describe(system, prompt, frames)

    def _post(self, path, body):
        body=dict(body)
        limit=getattr(self,'output_token_limit',None)
        if limit and path=='/chat/completions':body['max_tokens']=limit
        req = urllib.request.Request(
            self.base_url + path, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        opener = urllib.request.build_opener(_NoRedirect())
        for attempt in range(self.attempts):
            try:
                deadline=time.monotonic()+self.timeout
                with opener.open(req, timeout=self.timeout) as response:
                    raw=read_response(response,32*1024*1024,deadline)
                    if len(raw) > 32 * 1024 * 1024:
                        raise ProviderError("模型返回内容超过大小限制")
                    try:
                        return json.loads(raw.decode("utf-8"))
                    except ValueError as exc:
                        raise ProviderError(f"模型 {self.model} 响应 JSON 不完整或无效（收到 {len(raw)} 字节，声明 {response.headers.get('Content-Length', '未知')} 字节）") from exc
            except urllib.error.HTTPError as exc:
                if (exc.code == 429 or 500 <= exc.code <= 599) and attempt + 1 < self.attempts:
                    time.sleep(min(2 ** attempt, 4))
                    continue
                detail = self._error_detail(exc)
                hint = ""
                if exc.code == 404 and "ark." in self.base_url:
                    hint = "；当前 Model ID 不存在或此 Key 无权访问，请在方舟开通该版本，或选择已开通的模型／Endpoint ID。不会转用内置模型"
                raise ProviderError(f"接口返回错误（{exc.code}）" + (f"：{detail}" if detail else "，请检查模型权限、密钥及额度") + hint, retryable=exc.code==429 or 500<=exc.code<=599,status=exc.code) from exc
            except (TimeoutError, socket.timeout) as exc:
                raise ProviderError(f"模型 {self.model} 请求 {path} 超时（{self.timeout} 秒），可稍后修复重试") from exc
            except (OSError, ValueError) as exc:
                detail = str(getattr(exc, "reason", exc)).replace(self.api_key, "[密钥已隐藏]") if self.api_key else str(exc)
                raise ProviderError(f"模型 {self.model} 请求 {path} 失败：{detail[:300]}") from exc
        raise ProviderError("模型请求失败")

    def _error_detail(self, response):
        """Expose actionable provider errors, never credentials or entire bodies."""
        try:
            payload = json.loads(response.read(8192).decode("utf-8"))
            error = payload.get("error", {})
            if not isinstance(error, dict):
                return ""
            code = str(error.get("code") or error.get("type") or "")
            message = str(error.get("message") or "")
            detail = ": ".join(item for item in (code, message) if item)
            if self.api_key:
                detail = detail.replace(self.api_key, "[密钥已隐藏]")
            detail = re.sub(r"(?i)Bearer\s+\S+|sk-[A-Za-z0-9_-]+", "[密钥已隐藏]", detail)
            return " ".join(detail.split())[:500]
        except (OSError, ValueError, AttributeError):
            return ""


def make_chat_client(provider, api_key, model, **options):
    base = options.pop("base_url", "") or PROVIDER_BASE_URLS.get(provider)
    if base is None:
        raise ProviderError("请选择支持的服务商")
    return ChatClient(base, api_key, model, **options)


def validate_image_model(model):
    name = model.lower()
    if name.startswith("minimax-h3-image"):return
    if (name.startswith("gpt-") and not name.startswith("gpt-image")) or name.startswith(("doubao-seed-", "minimax-", "deepseek")):
        raise ProviderError(f"{model} 是文字或视觉模型，请为海报选择 Seedream、GPT Image 或 image-01 图片模型")


class VolcengineImageClient:
    supports_reference_image = True
    def __init__(self, api_key, model, timeout=300, *, base_url=VOLCENGINE_BASE_URL,
                 attempts=1, download_timeout=300):
        validate_image_model(model)
        self.api_key, self.model = api_key, model
        self.client = ChatClient(base_url, api_key, model, timeout, attempts=attempts)
        self.download_timeout = download_timeout

    def generate(self, prompt, size="2048x2048", *, reference_image=None):
        body = {
            "model": self.model, "prompt": prompt, "size": size, "response_format": "url",
        }
        if reference_image is not None:
            body["image"] = image_data_url(reference_image)
        payload = self.client._post("/images/generations", body)
        return self._image(payload)

    def _image(self, payload):
        try:
            result = payload["data"][0]
            if result.get("b64_json"):
                return base64.b64decode(result["b64_json"], validate=True)
            url = result["url"]
            if urllib.parse.urlsplit(url).scheme != "https":
                raise ValueError()
            with urllib.request.urlopen(url, timeout=self.download_timeout) as response:
                data = response.read(24 * 1024 * 1024 + 1)
            if len(data) > 24 * 1024 * 1024:
                raise ValueError()
            return data
        except (KeyError, IndexError, TypeError, ValueError, OSError) as exc:
            raise ProviderError("图片结果下载失败或响应格式异常") from exc


class OpenAIImageClient(VolcengineImageClient):
    supports_reference_image = False
    def __init__(self, *args, response_model="", **kwargs):
        super().__init__(*args, **kwargs)
        self.response_model = response_model

    def generate(self, prompt, size="1024x1536"):
        if self.response_model:
            payload = self.client._post("/responses", {
                "model": self.response_model, "input": prompt, "store": False,
                "tools": [{"type": "image_generation", "model": self.model, "size": size}],
                "tool_choice": {"type": "image_generation"},
            })
            for item in payload.get("output", []):
                if item.get("type") == "image_generation_call" and item.get("result"):
                    return self._image({"data": [{"b64_json": item["result"]}]})
            raise ProviderError("Responses 未返回海报图片")
        payload = self.client._post("/images/generations", {
            "model": self.model, "prompt": prompt, "size": size,
        })
        return self._image(payload)


class MiniMaxImageClient(VolcengineImageClient):
    @property
    def supports_reference_image(self):return self.model.startswith('MiniMax-H3-Image')

    def generate(self, prompt, size="3:4", *, reference_image=None):
        if self.model.startswith('MiniMax-H3-Image'):
            body=dict(model=self.model,prompt=prompt,size='1536x2048',response_format='url',n=1)
            route='/images/generations'
            if reference_image is not None:
                route='/images/edits';body.update(size='auto',images=[dict(image_url=image_data_url(reference_image))])
            return self._image(self.client._post(route,body))
        if reference_image is not None:raise ProviderError('当前MiniMax旧图片模型不支持参考图，请选择H3-Image',retryable=False)

        payload = self.client._post("/image_generation", {
            "model": self.model, "prompt": prompt, "aspect_ratio": "3:4",
            "response_format": "base64", "n": 1,
        })
        if payload.get("base_resp", {}).get("status_code", 0):
            raise ProviderError("MiniMax 图片生成失败，请检查图片模型权限和额度")
        images = payload.get("data", {}).get("image_base64") or payload.get("data", {}).get("image_base64s")
        if not images or not isinstance(images, list):
            raise ProviderError("MiniMax 未返回图片数据")
        return self._image({"data": [{"b64_json": images[0]}]})

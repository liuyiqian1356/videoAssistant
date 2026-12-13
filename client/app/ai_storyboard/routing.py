"""Use personal credentials per capability, otherwise the licensed server relay."""
import base64
import json
import copy
import hashlib
import threading
import time
import urllib.error
import urllib.request
from . import config
from .providers import ProviderError, make_chat_client, VolcengineImageClient, OpenAIImageClient, MiniMaxImageClient, image_data_url, validate_model_identifier,read_response
from ..license import config as license_config, hwid, store


def _relay(path, *, timeout=430, **fields):
    token = store.load().get('token')
    if not token:
        raise ProviderError('使用内置 AI 前请先激活软件')
    body = dict(fields, token=token, machine_id=hwid.get_machine_id())
    req = urllib.request.Request(license_config.SERVER_URL + path,
        data=json.dumps(body).encode('utf-8'),
        headers={'Content-Type': 'application/json'}, method='POST')
    try:
        deadline=time.monotonic()+timeout
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw=read_response(response,24*1024*1024,deadline)
            if len(raw)>24*1024*1024:raise ProviderError('内置AI响应超过24MB限制',retryable=False)
            return json.loads(raw.decode('utf-8'))
    except urllib.error.HTTPError as exc:
        try:
            message = json.loads(exc.read().decode('utf-8')).get('message', '')
        except (ValueError, UnicodeError):
            message = ''
        raise ProviderError((message or f'内置 AI 服务返回错误（{exc.code}）').replace(token,'[凭据已隐藏]'),retryable=exc.code==429 or 500<=exc.code<=599,status=exc.code) from exc
    except TimeoutError as exc:
        raise ProviderError(f'内置AI请求超过{timeout}秒上限，可稍后重试') from exc
    except (OSError, ValueError) as exc:
        raise ProviderError(f'无法连接内置 AI 服务（{license_config.SERVER_URL}），请检查网络或配置个人 API Key') from exc


_models_lock = threading.Lock()
_models_cache = None


def server_models(*, refresh=False):
    """Cache public metadata briefly; generation always checks live server permissions."""
    global _models_cache
    identity = (license_config.SERVER_URL,
                hashlib.sha256(store.load().get('token', '').encode()).digest(),
                hwid.get_machine_id())
    with _models_lock:
        if not refresh and _models_cache and _models_cache[0] == identity and time.monotonic() < _models_cache[1]:
            return copy.deepcopy(_models_cache[2])
        result = _relay('/api/ai/config', timeout=12)
        _models_cache = (identity, time.monotonic() + 30, copy.deepcopy(result))
        return result



PROVIDER_LABELS = {"deepseek":"DeepSeek", "volcengine":"火山方舟", "openai":"OpenAI", "minimax":"MiniMax"}


def _route(client, source, provider, model):
    from urllib.parse import urlsplit
    endpoint = getattr(client, "base_url", "") or getattr(getattr(client, "client", None), "base_url", "")
    client.route_info = {"source":source, "provider":provider, "model":model,
                         "host":urlsplit(endpoint if source == "personal" else license_config.SERVER_URL).hostname or ""}
    return client


def route_label(client):
    info = getattr(client, "route_info", None)
    if not isinstance(info, dict):
        return "调用来源未标记"
    source = "个人 Key" if info.get("source") == "personal" else "后台内置"
    return f"{source} · {PROVIDER_LABELS.get(info.get('provider'), info.get('provider') or '服务端')} · {info.get('model') or '服务端模型'} · {info.get('host') or '服务端接口'}"

class ServerChatClient:
    def complete(self, system, user):
        result = _relay('/api/ai/generate', kind='text', system=system, prompt=user)
        if not isinstance(result.get('text'), str) or not result['text'].strip():
            raise ProviderError('内置文字模型未返回内容')
        return result['text']


class ServerImageClient:
    def __init__(self, model=""):
        self.model = model

    def generate(self, prompt, *, reference_image=None):
        fields = {"kind": "image", "prompt": prompt}
        if reference_image is not None:
            if not self.supports_reference_image:
                raise ProviderError("当前后台内置海报模型不支持参考图编辑，请改用 MiniMax-H3-Image")
            fields["images"] = [image_data_url(reference_image)]
        result = _relay('/api/ai/generate', **fields)
        try:
            return base64.b64decode(result['b64_json'], validate=True)
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError('内置图片模型返回格式异常') from exc


def _profile(cfg, kind):
    settings = config.settings(cfg)
    provider = settings.get(f"{kind}_provider", "volcengine" if kind != "text" else "deepseek")
    if provider == "builtin":
        return provider, {}
    profile = settings["providers"].get(provider)
    if profile is None or (kind == "image" and provider == "deepseek"):
        raise ProviderError("所选服务商不支持该用途")
    return provider, profile


def chat_client(cfg=None):
    provider, profile = _profile(cfg, "text")
    if profile.get("api_key", "").strip():
        if not profile.get("model", "").strip():
            raise ProviderError("已填写个人文字 Key，请先在模型配置中选择文字模型")
        return _personal_chat(provider, profile, profile["model"], profile["timeout"])
    model = server_models().get("text", {})
    if not model.get("enabled"):
        raise ProviderError("后台尚未启用内置文字模型，请配置个人 API Key 或联系管理员")
    return _route(ServerChatClient(), "builtin", model.get("provider", ""), model.get("model", ""))


def _personal_chat(provider, profile, model, timeout):
    validate_model_identifier(provider, model.strip(), profile["base_url"])
    client = make_chat_client(
        provider, profile["api_key"].strip(), model.strip(),
        base_url=profile["base_url"].strip(), timeout=int(timeout),
        protocol=profile["protocol"] if provider == "openai" else "chat",
        attempts=int(profile["attempts"]),
        disable_thinking=bool(profile["disable_thinking"]) and provider in ("volcengine","deepseek"),
    )
    return _route(client, "personal", provider, model.strip())


def image_settings(cfg):
    _provider, profile = _profile(cfg, "image")
    return (profile.get("image_api_key", "").strip() or profile.get("api_key", "").strip()), profile.get("image_model", "").strip()


def image_client(cfg=None):
    provider, profile = _profile(cfg, "image")
    key, model = image_settings(cfg)
    if key:
        if not model:
            raise ProviderError("已填写个人图片 Key，请先在模型配置中选择海报模型")
        validate_model_identifier(provider, model, profile["base_url"])
        options = dict(timeout=int(profile["image_timeout"]), base_url=profile["base_url"].strip(),
                       attempts=int(profile["attempts"]), download_timeout=int(profile["download_timeout"]))
        if provider == "openai":
            return _route(OpenAIImageClient(key, model, response_model=profile["poster_response_model"].strip(), **options), "personal", provider, model)
        return _route((MiniMaxImageClient if provider == "minimax" else VolcengineImageClient)(key, model, **options), "personal", provider, model)
    model = server_models().get("image", {})
    if not model.get("enabled"):
        raise ProviderError("未配置个人图片 Key，且后台尚未启用内置海报模型。保存服务商 Key 不等于启用图片模型；请在后台检查海报模型、启用状态和额度，或填写个人图片 Key")
    client = ServerImageClient(model.get("model", "后台内置"))
    client.supports_reference_image = model.get("provider") == "minimax" and model.get("model") == "MiniMax-H3-Image"
    return _route(client, "builtin", model.get("provider", ""), model.get("model", ""))


class ServerVisionClient:
    timeout=45
    def describe(self, system, prompt, frames):
        result = _relay("/api/ai/generate", timeout=self.timeout,kind="vision", system=system, prompt=prompt,
                        images=[image_data_url(path) for path in frames])
        text = result.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ProviderError("内置视觉模型未返回内容")
        return text


def vision_client(cfg=None):
    provider, profile = _profile(cfg, "vision")
    if profile.get("api_key", "").strip():
        model = profile.get("vision_model", "").strip()
        if not model:
            raise ProviderError("已填写个人 Key，请先在模型配置中选择分镜视觉模型")
        return _personal_chat(provider, profile, model, profile["vision_timeout"])
    model = server_models().get("vision", {})
    if not model.get("enabled"):
        raise ProviderError("后台尚未启用内置视觉模型，请配置火山方舟或 OpenAI 的视觉模型")
    return _route(ServerVisionClient(), "builtin", model.get("provider", ""), model.get("model", ""))

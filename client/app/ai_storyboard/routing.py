"""Use personal credentials per capability, otherwise the licensed server relay."""
import base64
import json
import urllib.error
import urllib.request
from . import config
from .providers import ProviderError, make_chat_client, VolcengineImageClient
from ..license import config as license_config, hwid, store


def _relay(path, **fields):
    token = store.load().get('token')
    if not token:
        raise ProviderError('使用内置 AI 前请先激活软件')
    body = dict(fields, token=token, machine_id=hwid.get_machine_id())
    req = urllib.request.Request(license_config.SERVER_URL + path,
        data=json.dumps(body).encode('utf-8'),
        headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=170) as response:
            return json.loads(response.read(24 * 1024 * 1024 + 1024).decode('utf-8'))
    except urllib.error.HTTPError as exc:
        try:
            message = json.loads(exc.read().decode('utf-8')).get('message', '')
        except (ValueError, UnicodeError):
            message = ''
        raise ProviderError(message or f'内置 AI 服务返回错误（{exc.code}）') from exc
    except (OSError, ValueError) as exc:
        raise ProviderError('无法连接内置 AI 服务，请检查网络或配置个人 API Key') from exc


def server_models():
    return _relay('/api/ai/config')


class ServerChatClient:
    def complete(self, system, user):
        result = _relay('/api/ai/generate', kind='text', system=system, prompt=user)
        if not isinstance(result.get('text'), str) or not result['text'].strip():
            raise ProviderError('内置文字模型未返回内容')
        return result['text']


class ServerImageClient:
    def generate(self, prompt):
        result = _relay('/api/ai/generate', kind='image', prompt=prompt)
        try:
            return base64.b64decode(result['b64_json'], validate=True)
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError('内置图片模型返回格式异常') from exc


def chat_client(cfg=None):
    cfg = config.load() if cfg is None else cfg
    if cfg.get('api_key', '').strip():
        if not cfg.get('provider') or not cfg.get('model', '').strip():
            raise ProviderError('已填写个人文字 Key，请补全服务商和模型 ID')
        return make_chat_client(cfg['provider'], cfg['api_key'].strip(), cfg['model'].strip())
    model = server_models().get('text', {})
    if not model.get('enabled'):
        raise ProviderError('后台尚未启用内置文字模型，请配置个人 API Key 或联系管理员')
    return ServerChatClient()


def image_settings(cfg):
    # Older versions shared the Ark text key with image generation.
    if 'image_api_key' in cfg:
        return cfg.get('image_api_key', '').strip(), cfg.get('image_model', '').strip()
    return (cfg.get('api_key', '').strip() if cfg.get('provider') == 'volcengine' else ''), cfg.get('image_model', '').strip()


def image_client(cfg=None):
    cfg = config.load() if cfg is None else cfg
    key, model = image_settings(cfg)
    if key:
        if not model:
            raise ProviderError('已填写个人图片 Key，请补全图片模型 ID')
        return VolcengineImageClient(key, model)
    model = server_models().get('image', {})
    if not model.get('enabled'):
        raise ProviderError('后台尚未启用内置图片模型，请配置个人图片 API Key 或联系管理员')
    return ServerImageClient()

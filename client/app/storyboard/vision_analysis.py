"""Retry a complete visual-description + JSON-validation operation per shot."""
from __future__ import annotations

import time
from ..ai_storyboard.generator import _extract_json
from ..ai_storyboard.routing import route_label

MAX_RETRIES = 3
SYSTEM = (
    "你是影视分镜分析师，根据关键帧分析实际画面。"
    "台词只采用已提供文字，不从静态图片臆造环境音、配乐或剧情后续。"
    "只输出一个完整、合法的 JSON 对象，所有字段值使用字符串。"
    "字符串内引用台词时请使用中文引号「」，不要使用未转义的英文双引号。"
)


from ..ai_storyboard.retry import run_model_task, single_attempt, ModelTaskFailed, ModelTaskCancelled, _wait_retry

class VisionAnalysisFailed(ModelTaskFailed):
    pass

def analyze_shot(client, prompt, frames, log, should_stop, label):
    log("delivery", f"{label}：视觉分析调用 {route_label(client)}")
    client = single_attempt(client)
    from ..ai_storyboard.providers import ChatClient
    if isinstance(client,ChatClient):
        client.timeout=min(client.timeout,45)
        client.vision_max_side=768;client.vision_quality=76;client.output_token_limit=1800
        host=__import__('urllib.parse',fromlist=['urlsplit']).urlsplit(client.base_url).hostname or ''
        if host=='api.deepseek.com' or (host.startswith('ark.') and host.endswith('.volces.com')):
            client.disable_thinking=True
    def action():
        result = _extract_json(client.describe(SYSTEM, prompt, frames))
        if not isinstance(result, dict):
            raise ValueError("视觉模型未返回对象")
        if not any(isinstance(result.get(key), str) and result[key].strip()
                   for key in ("shot_summary", "prompt", "character_asset")):
            raise ValueError("视觉模型未返回有效镜头描述")
        return result
    try:
        return run_model_task(action, label=f"{label}：视觉分析", log=log, should_stop=should_stop,
                              wait=_wait_retry, model_client=client,max_retries=1)
    except ModelTaskCancelled:
        return None
    except ModelTaskFailed as exc:
        raise VisionAnalysisFailed(str(exc).split(" — ", 1)[-1], exc.attempts) from exc

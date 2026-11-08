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


class VisionAnalysisFailed(RuntimeError):
    def __init__(self, reason, attempts):
        self.attempts = attempts
        super().__init__(f"首次调用后已重试 {attempts - 1} 次仍未完成 — {reason}")


def _wait_retry(seconds, should_stop):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if should_stop():
            return False
        time.sleep(min(.1, max(0, until - time.monotonic())))
    return not should_stop()


def analyze_shot(client, prompt, frames, log, should_stop, label):
    log("delivery", f"{label}：视觉分析调用 {route_label(client)}")
    # Our ChatClient disables its transport retry here so the user-visible
    # limit means four requests at most, even for 429/server errors.
    once = getattr(type(client), "describe_once", None)
    describe = client.describe_once if callable(once) else client.describe
    for attempt in range(MAX_RETRIES + 1):
        if should_stop():
            return None
        try:
            retry_hint = "\n上次请求未完成或输出格式无效。请重新分析，确保 JSON 完整闭合、引号正确转义。" if attempt else ""
            result = _extract_json(describe(SYSTEM, prompt + retry_hint, frames))
            if not isinstance(result, dict):
                raise ValueError("视觉模型未返回对象")
            if not any(isinstance(result.get(key), str) and result[key].strip()
                       for key in ("shot_summary", "prompt", "character_asset")):
                raise ValueError("视觉模型未返回有效镜头描述")
            if should_stop():
                return None
            if attempt:
                log("delivery", f"{label}：视觉分析已补全（第 {attempt} 次重试成功）")
            return result, attempt + 1
        except Exception as exc:
            if should_stop():
                return None
            reason = str(exc).split("；原始内容：", 1)[0][:700]
            if attempt == MAX_RETRIES:
                raise VisionAnalysisFailed(reason, attempt + 1) from exc
            log("delivery", f"{label}：本次视觉分析未完成，将重试 {attempt + 1}/{MAX_RETRIES} — {reason}")
            if not _wait_retry(min(2 ** attempt, 4), should_stop):
                return None

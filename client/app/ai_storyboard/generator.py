"""Turns a topic into a structured storyboard: ask a chat model for JSON,
parse the result into Scene/Storyboard objects.
"""
from __future__ import annotations

import json
import ast
import re

from .models import Scene, Storyboard
from .providers import ChatClient, ProviderError

SYSTEM_PROMPT = (
    "你是短视频分镜师。根据用户给的主题，输出 JSON，"
    '格式为 {"title": "...", "scenes": [{"narration": "...", "visual_prompt": "..."}, ...]}。'
    "narration 是这一镜的旁白/台词，visual_prompt 是给图片生成模型的画面描述（英文更利于出图，可中英混合）。"
    "只输出 JSON，不要有任何其它文字或 Markdown 代码块标记。"
)


def _extract_json(text: str) -> dict:
    text = text.strip()
    # Models sometimes ignore the "no markdown" instruction and wrap the
    # JSON in ```json ... ``` fences anyway -- pull out the outermost
    # {...} rather than trusting the whole response to be bare JSON.
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ProviderError(f"AI 返回内容不是 JSON：{text[:300]}")
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError as e:
        # Some providers emit Python-style dictionaries or trailing commas.
        # literal_eval never executes code; accept only an object and leave
        # domain/schema validation to the caller.
        try:
            repaired = re.sub(r",\s*([}\]])", r"\1", match.group(0))
            try: value = json.loads(repaired)
            except json.JSONDecodeError: value = ast.literal_eval(repaired)
            if isinstance(value, dict): return value
        except (ValueError, SyntaxError, TypeError, RecursionError):
            pass
        raise ProviderError(f"AI 返回的 JSON 无法解析：{e}；原始内容：{text[:300]}") from e


def generate_storyboard(client: ChatClient, topic: str, scene_count: int = 6, *, log=lambda *_: None, should_stop=lambda: False) -> Storyboard:
    from .retry import run_model_task, single_attempt
    client = single_attempt(client)
    user_prompt = f"主题：{topic}\n生成 {scene_count} 个分镜。"
    def action():
        data = _extract_json(client.complete(SYSTEM_PROMPT, user_prompt))
        if not isinstance(data, dict) or not isinstance(data.get("scenes"), list):
            raise ProviderError("AI 未返回有效分镜列表")
        scenes = []
        for i, item in enumerate(data["scenes"], 1):
            if not isinstance(item, dict) or not isinstance(item.get("visual_prompt"), str) or not item["visual_prompt"].strip():
                raise ProviderError(f"第 {i} 镜缺少画面描述")
            if not isinstance(item.get("narration", ""), str):
                raise ProviderError(f"第 {i} 镜旁白格式无效")
            scenes.append(Scene(index=i, narration=item.get("narration", ""), visual_prompt=item["visual_prompt"]))
        if not scenes:
            raise ProviderError("AI 返回的分镜列表为空")
        return Storyboard(title=data.get("title", topic), scenes=scenes)
    return run_model_task(action, label="AI 分镜脚本", log=log, should_stop=should_stop,
                          model_client=client)[0]

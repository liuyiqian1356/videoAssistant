"""Turns a topic into a structured storyboard: ask a chat model for JSON,
parse the result into Scene/Storyboard objects.
"""
from __future__ import annotations

import json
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
        raise ProviderError(f"AI 返回的 JSON 无法解析：{e}；原始内容：{text[:300]}") from e


def generate_storyboard(client: ChatClient, topic: str, scene_count: int = 6) -> Storyboard:
    user_prompt = f"主题：{topic}\n生成 {scene_count} 个分镜。"
    raw = client.complete(SYSTEM_PROMPT, user_prompt)
    data = _extract_json(raw)

    scenes = [
        Scene(index=i, narration=s.get("narration", ""), visual_prompt=s.get("visual_prompt", ""))
        for i, s in enumerate(data.get("scenes", []), start=1)
    ]
    if not scenes:
        raise ProviderError("AI 返回的分镜列表为空")
    return Storyboard(title=data.get("title", topic), scenes=scenes)

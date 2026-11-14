"""Work-level handoff files used alongside the video and storyboard exports."""
from __future__ import annotations

import io
import hashlib
import json
import re
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

from .poster import compose_poster, select_theme_frame
from ..ai_storyboard.retry import generate_image, ModelTaskCancelled

SYNOPSIS_LIMIT = 100


def limit_synopsis(text):
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= SYNOPSIS_LIMIT:
        return text
    prefix = text[:SYNOPSIS_LIMIT - 1]
    boundary = max(prefix.rfind(mark) for mark in "。！？!?")
    if boundary >= 50:
        return prefix[:boundary + 1]
    return prefix.rstrip("，、；：,;: ") + "…"


def read_text(folder, name):
    path = folder / name
    if not path.is_file():
        return ""
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        return data.decode("gb18030").strip()


def export_metadata(source, target, title, videos, *, synopsis="", episode_count=None):
    synopsis = limit_synopsis(synopsis or read_text(source, "简介.txt"))
    count = str(episode_count) if episode_count is not None else (read_text(source, "集数.txt") or str(len(videos)))
    fallback = f"《{title}》。本次交付包含 {len(videos)} 个源视频，剧情简介待补充。"
    for name, value in (("简介.txt", synopsis or fallback), ("集数.txt", count)):
        path = target / name
        if (not path.exists() or (source / name).is_file() or (name == "简介.txt" and synopsis)
                or (name == "集数.txt" and episode_count is not None)):
            path.write_text(value + "\n", encoding="utf-8")
    return read_text(target, "简介.txt"), read_text(target, "集数.txt")


def export_poster(source, target, title, synopsis, video, log, should_stop, *, reuse_source=True, videos=None, force=False, require_ai=False):
    output = target / "海报.jpg"
    marker = target / ".poster-meta.json"
    signature = {"styleVersion": 6, "title": title}
    try:
        cached = json.loads(marker.read_text(encoding="utf-8")) if output.is_file() and marker.is_file() else {}
        if not force and output.is_file() and all(cached.get(k)==v for k,v in signature.items()):
            if require_ai and cached.get("aiComplete") is False:
                raise RuntimeError("此前 AI 海报生成失败，已保留替代海报，请点击修复重试")
            log("delivery", f"保留已有主题海报：{output.name}")
            return
    except (OSError, ValueError):
        pass
    if should_stop():
        return
    cover = next((path for path in sorted(source.iterdir())
                  if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".jgp", ".png", ".webp"}
                  and path.stem in {"海报", "封面", "交付海报", "主题图", title}), None)
    image = None
    ai_error = None
    theme_cache = target / ".delivery-cache" / "poster-theme.png"
    theme_meta = theme_cache.with_suffix(".json")
    theme_signature = {"title":title, "synopsis":hashlib.sha256(synopsis.encode()).hexdigest(),
                       "source":str(source.resolve()), "cover":str(cover or ""),
                       "coverMtime":cover.stat().st_mtime_ns if cover else 0}
    def compose_generated(original):
        # Keep successfully generated artwork if only local layout/save failed.
        # Repair can finish that step without paying for another image request.
        composed = compose_poster(original, title, layout_ready=True)
        theme_cache.parent.mkdir(parents=True, exist_ok=True)
        original.convert("RGB").save(theme_cache, format="PNG")
        theme_meta.write_text(json.dumps(theme_signature, ensure_ascii=False), encoding="utf-8")
        return composed
    cached_theme = None
    if theme_cache.is_file() and theme_meta.is_file():
        try:
            if json.loads(theme_meta.read_text(encoding="utf-8")) == theme_signature:
                with Image.open(theme_cache) as original:
                    cached_theme = original.convert("RGB")
        except (OSError, ValueError):
            pass
    if cached_theme is not None:
        try:
            image = compose_poster(cached_theme, title, layout_ready=True)
            log("delivery", "复用已成功生成的 AI 主题图，仅补全标题排版")
        except Exception as exc:
            ai_error = exc
            log("delivery", f"缓存主题图含有冲突文字，改用干净主题画面 — {exc}")
    if image is not None:
        pass
    elif cover:
        if not reuse_source and cover.stem != "主题图":
            from ..ai_storyboard.routing import image_client, route_label
            try:
                client = image_client()
                log("delivery", f"AI 海报调用：{route_label(client)}")
                if getattr(client, "supports_reference_image", False):
                    data = generate_image(client,
                        "将参考海报改为无字影视主题画面，保留主要人物外形、服饰、人物关系和核心道具。"
                        "去掉所有原有文字、标题、标志，以真实场景细节自然补全原文字区域。"
                        "竖版3:4构图，所有人物（含头发、帽子）须位于画面35%高度以下，上方30%仅呈现场景，不放人物或道具，禁止纯色标题区或色块。"
                        f"新作品主题：{title}。剧情参考：{synopsis[:1000]}", reference_image=cover, log=log, should_stop=should_stop)
                    if should_stop():
                        return
                    with Image.open(io.BytesIO(data)) as original:
                        image = compose_generated(original)
            except Exception as exc:
                ai_error = exc
                log("delivery", f"主题海报重绘不可用，保留主题素材排版 — {exc}")
        if image is None:
            with Image.open(cover) as original:
                image = (ImageOps.exif_transpose(original).convert("RGB") if reuse_source
                         else compose_poster(original, title, existing_cover=cover.stem != "主题图"))
        log("delivery", "已采用源主题海报画面" + ("，重新排版新剧名" if not reuse_source else ""))
    elif synopsis and "剧情简介待补充" not in synopsis:
        from ..ai_storyboard.routing import image_client, route_label
        try:
            client = image_client()
            log("delivery", f"AI 海报调用：{route_label(client)}")
            data = generate_image(client,
                "创作高品质竖版影视宣传海报的无字主题主视觉，人物关系和故事冲突鲜明，电影级光影，"
                "主角中景或全身，结合标志性场景和关键道具，多层次构图。所有人物（含头发、帽子和手臂）放在画面35%高度以下，上方30%仅呈现场景，不能放人物，"
                "顶部仍有真实场景细节，文字会直接叠在画面上，禁止纯色背景、标题色块和刻意留白。"
                "不要任何文字、字母、标志、边框、水印；避免单张夸张面部大特写和畸变。"
                f"作品主题《{title}》。剧情：{synopsis[:1000]}", log=log, should_stop=should_stop
            )
            if should_stop():
                return
            with Image.open(io.BytesIO(data)) as original:
                image = compose_generated(original)
            log("delivery", "AI 主题画面已生成，已完成艺术标题排版")
        except Exception as exc:
            ai_error = exc
            log("delivery", f"AI 海报不可用，改为多场景选取主题画面 — {exc}")
    if image is None:
        theme_errors = []
        theme = select_theme_frame(videos or [video], should_stop, log, title=title, synopsis=synopsis, on_ai_failure=theme_errors.append)
        if theme_errors and ai_error is None:
            ai_error = theme_errors[0]
        if theme is None or should_stop():
            return
        image = compose_poster(theme, title)
        log("delivery", "已从多个候选场景制作主题海报，采用完整画面与艺术标题")
    if should_stop():
        return
    with tempfile.TemporaryDirectory(prefix="poster-", dir=target) as temporary:
        staged = Path(temporary) / output.name
        image.save(staged, format="JPEG", quality=95)
        staged.replace(output)
        metadata = Path(temporary) / marker.name
        metadata.write_text(json.dumps(dict(signature, aiComplete=ai_error is None), ensure_ascii=False), encoding="utf-8")
        metadata.replace(marker)
    log("delivery", f"主题海报已交付：{output.name}")
    if require_ai and ai_error is not None:
        raise RuntimeError(f"AI 海报失败（已保留替代海报，可修复重试）— {ai_error}") from ai_error

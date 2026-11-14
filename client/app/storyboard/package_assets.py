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


def _poster_audience_direction(title, synopsis):
    """Infer a broad commercial audience cue for the poster art prompt.

    This is intentionally heuristic: it steers composition without claiming
    character identity or replacing the supplied story with a new premise.
    Any glamour direction is limited to clearly adult, tasteful styling.
    """
    text = f"{title} {synopsis}".lower()
    female_audience = ("女频", "甜宠", "霸总", "总裁", "先婚后爱", "追妻", "言情", "恋爱", "宫斗", "宅斗", "穿书", "替嫁", "双向奔赴")
    male_audience = ("男频", "逆袭", "修仙", "玄幻", "战神", "赘婿", "兵王", "神医", "末世", "江湖", "武侠", "探案", "悬疑", "复仇")
    female_score = sum(1 for cue in female_audience if cue in text)
    male_score = sum(1 for cue in male_audience if cue in text)
    adult_tasteful = (
        "只对明确成年的角色表现成熟魅力；仅通过电影级造型、表情、姿态、服装剪裁和光影展现性感，优雅克制，不裸露、不低俗。"
        "年龄不明或未成年角色只呈现自然健康的角色魅力，不突出身材或性感；不改变原故事的人物关系和身份。"
    )
    if female_score > male_score:
        return (
            "采用女性观众偏好的高质感情感剧宣传视觉：突出成熟、英俊、有气场的男性主角的面部轮廓、眼神、身形和精致造型；"
            "女性角色也要美丽、时尚、有辨识度，呈现真实情感张力与角色关系，避免俗套霸总摆拍。" + adult_tasteful
        )
    if male_score > female_score:
        return (
            "采用男性观众偏好的强情节商业剧宣传视觉：突出有力量感的主角与鲜明冲突；若故事中有成年女性角色，"
            "以美貌、气质、优雅身形和有吸引力的造型提升视觉焦点，同时保留角色性格与剧情关系，不喧宾夺主。" + adult_tasteful
        )
    return (
        "采用兼顾男女观众的院线级商业剧宣传视觉：主角魅力鲜明、人物关系一眼可读，突出面部表情、造型和有张力的姿态；"
        "配角不遮挡主角，避免无关人物堆叠。" + adult_tasteful
    )


def _poster_art_prompt(title, synopsis, *, reference=False):
    audience = _poster_audience_direction(title, synopsis)
    framing = (
        "竖版3:4构图，重要人物脸部和身体完整清晰，视觉重心集中，主角位于画面中部偏下，"
        "画面上方约18%保留有真实环境纹理、低细节但有层次的场景空间供后续标题排版；"
        "不得出现纯色留白带、色块、边框或文字。标题由程序后期排版，画面内不要生成任何字、字母、标志或水印。"
    )
    if reference:
        return (
            "将参考图重新设计为精致、经典、极具吸引力的影视宣传海报主视觉。保留原故事的人物身份、外形特征、服饰、关系和关键道具，"
            "将原封面作为人物造型、场景氛围和色彩依据，不要无故新增人物或改写关系；在不牺牲面部和主体构图的前提下重新安排景别，让主角更醒目。"
            "人物表情自然、有情绪张力，真实场景丰富，电影级明暗层次与色彩，避免廉价拼贴感；清理原有标题文字区域但不要抹掉人物或重要道具。"
            + audience + framing + f"作品主题：《{title}》。剧情依据：{synopsis[:1000]}。"
        )
    return (
        "创作一张经典、精致、强吸引力的竖版影视宣传海报主视觉，不是普通剧照或人物证件照。"
        "用一个明确的主角/主角组合建立视觉中心，以人物眼神、表情、姿态和故事冲突抓住观众；"
        "安排有纵深的标志性场景、关键道具、前中后景和电影级光影，色彩鲜明但有高级感，人物面部自然、比例准确，避免拥挤和重复人物。"
        + audience + framing + f"作品主题：《{title}》。剧情依据：{synopsis[:1000]}。"
    )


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
    signature = {"styleVersion": 8, "title": title}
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
        theme_cache.parent.mkdir(parents=True, exist_ok=True)
        original.convert("RGB").save(theme_cache, format="PNG")
        theme_meta.write_text(json.dumps(theme_signature, ensure_ascii=False), encoding="utf-8")
        return compose_poster(original, title, layout_ready=True)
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
                        _poster_art_prompt(title, synopsis, reference=True),
                        reference_image=cover, log=log, should_stop=should_stop)
                    if should_stop():
                        return
                    with Image.open(io.BytesIO(data)) as original:
                        image = compose_generated(original)
            except Exception as exc:
                ai_error = exc
                log("delivery", f"主题海报重绘不可用，保留主题素材排版 — {exc}")
        if image is None:
            with Image.open(cover) as original:
                # Keep the full reference composition. The local composer
                # recognizes an already matching title and preserves it;
                # otherwise it avoids the old lettering and subjects.
                image = compose_poster(ImageOps.exif_transpose(original), title,
                                       existing_cover=cover.stem != "主题图")
        log("delivery", "已借鉴源封面/海报构图" + ("并重新排版新剧名" if not reuse_source else "，保留原作主题"))
    elif synopsis and "剧情简介待补充" not in synopsis:
        from ..ai_storyboard.routing import image_client, route_label
        try:
            client = image_client()
            log("delivery", f"AI 海报调用：{route_label(client)}")
            data = generate_image(client,
                _poster_art_prompt(title, synopsis), log=log, should_stop=should_stop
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

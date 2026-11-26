"""Work-level handoff files used alongside the video and storyboard exports."""
from __future__ import annotations

import io
import hashlib
import json
import re
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

from .poster import PosterArtworkRejected, clean_reference_lettering, compose_poster, select_theme_frame
from ..ai_storyboard.retry import MAX_RETRIES, generate_image, ModelTaskCancelled

SYNOPSIS_LIMIT = 100
POSTER_IMAGE_EXTS = {".jpg", ".jpeg", ".jgp", ".jfif", ".png", ".webp", ".bmp"}


def find_cover_image(source, title=""):
    """Prefer an explicit cover, then the strongest image candidate in the work folder."""
    source = Path(source)
    if not source.is_dir():
        return None
    candidates = []
    for path in source.iterdir():
        if not path.is_file() or path.suffix.lower() not in POSTER_IMAGE_EXTS:
            continue
        name = path.stem.casefold().strip()
        if name.startswith(".") or any(term in name for term in (
            "截图", "工程图", "关键帧", "素材", "片段", "二维码", "screenshot", "preview", "frame", "shot", "logo", "icon",
        )):
            continue
        try:
            with Image.open(path) as image:
                width, height = image.size
                image.verify()
            if width < 120 or height < 120:
                continue
            priority = 0
            if name in {"cover", "poster", "封面", "海报", "交付海报", "主题图"}:
                priority = 3
            elif any(term in name for term in ("cover", "poster", "封面", "海报")) or name == title.casefold():
                priority = 2
            elif any(term in name for term in ("thumb", "thumbnail", "剧照", "主图")):
                priority = 1
            portrait = 1 if height > width else 0
            candidates.append((priority, portrait, width * height, path))
        except (OSError, ValueError):
            continue
    return max(candidates, key=lambda item: item[:3] + (item[3].name.casefold(),))[3] if candidates else None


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


def _poster_art_prompt(title, synopsis, *, reference=False, cover_insights="", extra_prompt="", retry=0):
    custom = extra_prompt.strip()[:3000]
    audience = _poster_audience_direction(title, synopsis)
    framing = (
        "竖版3:4构图，重要人物脸部清晰，视觉重心集中。为后期标题预留足够空间，可在上方、人物侧边或下半身衣服处，"
        "保留真实场景纹理与光影，不能是纯色留白；标题不会遮住人物脸部，主角和关键道具仍应醒目；"
        "不得出现纯色留白带、色块、边框或文字。标题由程序后期排版，画面内不要生成任何字、字母、标志或水印。"
    )
    if reference:
        default = (
            "将参考图重新设计为精致、经典、极具吸引力的影视宣传海报主视觉。海报画面主体必须是原封面中的剧中主角，"
            "优先保留并突出封面中最重要的主角，不要用无关演员或新造人物替换；保留人物身份、外形特征、服饰、关系和关键道具。"
            "把原封面作为人物与剧情高光的第一依据，简介只用于补充；不要无故新增人物或改写关系。"
            "只调整景别、背景、姿态和光影；主角的脸型、五官、发型、肤色、年龄感与辨识度必须与参考封面一致，不能换脸或替换演员。"
            "主角要一眼可辨，面部与人物魅力清晰突出，剧情冲突/情绪高光也要能从封面信息中读出来。"
            "人物表情自然、有情绪张力，真实场景丰富，电影级明暗层次与色彩，避免廉价拼贴感；清理原有标题文字区域但不要抹掉人物或重要道具。"
            + audience + framing
            + (f"封面人物与高光识别结果：{cover_insights[:1200]}。" if cover_insights else "")
            + f"剧情与人物依据：{synopsis[:1000]}。剧名由程序后期添加，不要在画面中写出剧名。"
        )
    else:
        default = (
            "创作一张经典、精致、强吸引力的竖版影视宣传海报主视觉，不是普通剧照或人物证件照。"
            "用一个明确的主角/主角组合建立视觉中心，以人物眼神、表情、姿态和故事冲突抓住观众；"
            "安排有纵深的标志性场景、关键道具、前中后景和电影级光影，色彩鲜明但有高级感，人物面部自然、比例准确，避免拥挤和重复人物。"
            + audience + framing + f"剧情与人物依据：{synopsis[:1000]}。剧名由程序后期添加，不要在画面中写出剧名。"
            + (f"已有封面识别信息：{cover_insights[:1200]}。" if cover_insights else "")
        )
    if retry:
        corrections = (
            "上次生成的画面把文字画在了人物脸上。本次只生成无字的影视画面，参考图中的标题、广告字和标识一律不要复制。",
            "前两次都出现脸部文字。本次重新设计构图：人物面部与头发完整清晰；原图中有字的区域改成自然场景、布料或光影，不画任何字形。",
            "此前反复出现脸部文字。本次将参考图仅用于人物身份和造型；背景与构图重新创作成完全没有可读字、伪文字、字幕和标志的摄影画面。",
        )
        default += "\n【针对上次失败的修正】" + corrections[min(retry, len(corrections)) - 1]
    if not custom:
        return default
    return (
        f"【最高优先级：用户补充提示词】{custom}\n"
        "【默认创作建议】以下要求只用于补充用户未指定的画面细节；若与用户补充提示词冲突，以用户补充提示词为准。\n"
        + default
        + f"\n【最终核对】必须优先落实用户补充提示词：{custom}"
    )


def _poster_cover_insights(cover, title, synopsis, log, should_stop):
    """Extract protagonist and hook evidence from a supplied source cover.

    Vision analysis is best-effort: if it is unavailable, OCR text and the
    original reference image still guide image generation.
    """
    evidence = []
    try:
        from ..ocr_rename.engine import extract_text
        text = extract_text(cover).strip()
        if text:
            # Do not echo the cover's literal title into the image prompt:
            # doing so invites the model to paint those words on the new art.
            evidence.append("原封面含标题或文案；仅参考其剧情含义，不复制字形")
    except Exception as exc:
        log("delivery", f"海报封面文字读取未完成，继续使用封面图像 — {exc}")

    if should_stop():
        return "；".join(evidence)
    try:
        from ..ai_storyboard.generator import _extract_json
        from ..ai_storyboard.retry import run_model_task, single_attempt
        from ..ai_storyboard.routing import vision_client, route_label

        client = single_attempt(vision_client())
        log("delivery", f"海报封面人物与高光识别调用：{route_label(client)}")

        def action():
            result = _extract_json(client.describe(
                "你是影视海报编辑，只根据输入封面识别画面和文字，不臆造人物身份或剧情。只返回合法 JSON。",
                "识别这张剧集封面。优先给出：主角是谁/位于哪里、外形服饰与表情、角色关系、关键道具、封面文字表达的剧情高光或冲突。"
                "保持简短；看不清或不能确定的字段写空字符串。简介仅作辅助："
                f"作品《{title}》，简介：{synopsis[:500]}。"
                '返回 {"protagonist":"","appearance":"","emotion":"","relationship":"","props":"","highlight":""}。',
                [cover],
            ))
            if not isinstance(result, dict):
                raise ValueError("封面识别结果不是 JSON 对象")
            parts = [f"{name}：{str(result.get(key, '')).strip()}" for key, name in (
                ("protagonist", "主角"), ("appearance", "外形服饰"),
                ("emotion", "情绪高光"), ("relationship", "人物关系"),
                ("props", "关键道具"), ("highlight", "剧情高光"),
            ) if isinstance(result.get(key, ""), str) and result.get(key, "").strip()]
            if not parts:
                raise ValueError("封面识别未返回人物或高光信息")
            return "；".join(parts)

        extracted = run_model_task(action, label="海报封面人物与高光识别", log=log,
                                   should_stop=should_stop, model_client=client)[0]
        evidence.insert(0, extracted)
    except ModelTaskCancelled:
        return "；".join(evidence)
    except Exception as exc:
        log("delivery", f"海报封面 AI 识别不可用，将直接以原封面为人物依据 — {exc}")
    return "；".join(evidence)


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


def export_poster(source, target, title, synopsis, video, log, should_stop, *, reuse_source=True, videos=None, force=False, require_ai=False, regenerate_image=False, cover_path=None):
    from ..ai_storyboard import config as ai_config
    extra_prompt = ai_config.load().get("poster_prompt", "")
    extra_prompt = extra_prompt.strip() if isinstance(extra_prompt, str) else ""
    output = target / "海报.jpg"
    marker = target / ".poster-meta.json"
    cover = Path(cover_path) if cover_path else find_cover_image(source, title)
    if cover is not None and not cover.is_file():
        raise FileNotFoundError(f"参考封面不存在：{cover}")
    cover_stat = cover.stat() if cover else None
    signature = {"styleVersion": 20, "title": title, "promptHash": hashlib.sha256(extra_prompt.encode()).hexdigest(),
                 "cover": str(cover.resolve()) if cover else "", "coverMtime": cover_stat.st_mtime_ns if cover_stat else 0,
                 "coverSize": cover_stat.st_size if cover_stat else 0}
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
    if cover:
        log("delivery", f"海报优先参考封面：{cover.name}")
    image = None
    ai_error = None
    theme_cache = target / ".delivery-cache" / "poster-theme.png"
    theme_meta = theme_cache.with_suffix(".json")
    theme_signature = {"cleaningVersion": 3, "artPromptVersion": 4, "title":title, "synopsis":hashlib.sha256(synopsis.encode()).hexdigest(),
                       "source":str(source.resolve()), "cover":signature["cover"],
                       "coverMtime":signature["coverMtime"], "coverSize":signature["coverSize"],
                       "promptHash":signature["promptHash"]}
    def compose_generated(original):
        # Keep successfully generated artwork if only local layout/save failed.
        # Repair can finish that step without paying for another image request.
        try:
            composed = compose_poster(original, title, layout_ready=True)
        except PosterArtworkRejected:
            # Artwork with text over a face cannot become a reusable theme.
            theme_cache.unlink(missing_ok=True)
            theme_meta.unlink(missing_ok=True)
            raise
        except Exception:
            theme_cache.parent.mkdir(parents=True, exist_ok=True)
            original.convert("RGB").save(theme_cache, format="PNG")
            theme_meta.write_text(json.dumps(theme_signature, ensure_ascii=False), encoding="utf-8")
            raise
        theme_cache.parent.mkdir(parents=True, exist_ok=True)
        original.convert("RGB").save(theme_cache, format="PNG")
        theme_meta.write_text(json.dumps(theme_signature, ensure_ascii=False), encoding="utf-8")
        return composed

    def generate_clean_art(client, prompt_for_attempt, **kwargs):
        for attempt in range(MAX_RETRIES + 1):
            data = generate_image(client, prompt_for_attempt(attempt)+'\n强制画面要求：只生成无字主题画面，不绘制任何标题、字幕、汉字、字母或水印。剧名由本地后期排版。参考图中的旧文字必须去除，保留人物身份。', log=log, should_stop=should_stop, **kwargs)
            if should_stop():
                return None
            try:
                with Image.open(io.BytesIO(data)) as original:
                    return compose_generated(original)
            except PosterArtworkRejected as exc:
                if attempt == MAX_RETRIES:
                    raise
                log("delivery", f"AI 海报画面文字遮挡脸部，重新生成 {attempt + 1}/{MAX_RETRIES} — {exc}")
        return None
    cached_theme = None
    if not regenerate_image and theme_cache.is_file() and theme_meta.is_file():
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
        except PosterArtworkRejected as exc:
            theme_cache.unlink(missing_ok=True)
            theme_meta.unlink(missing_ok=True)
            ai_error = exc
            log("delivery", f"缓存主题图文字遮挡脸部，重新生成主题画面 — {exc}")
        except Exception as exc:
            ai_error = exc
            log("delivery", f"缓存主题图含有冲突文字，改用干净主题画面 — {exc}")
    if image is not None:
        pass
    elif cover:
        if not reuse_source and (cover.stem != "主题图" or regenerate_image):
            from ..ai_storyboard.routing import image_client, route_label
            try:
                client = image_client()
                if getattr(client, "supports_reference_image", False):
                    cover_insights = _poster_cover_insights(cover, title, synopsis, log, should_stop)
                    if should_stop():
                        return
                    log("delivery", f"AI 海报参考图调用：{route_label(client)}")
                    with Image.open(cover) as original, tempfile.TemporaryDirectory(prefix="poster-reference-", dir=target) as temporary:
                        cleaned, removed = clean_reference_lettering(original)
                        reference = cover
                        if removed:
                            reference = Path(temporary) / "reference.png"
                            cleaned.save(reference)
                            log("delivery", f"参考封面已清理 {removed} 处可识别文字，保留原封面文件")
                        image = generate_clean_art(client,
                            lambda attempt: _poster_art_prompt(title, synopsis, reference=True,
                                cover_insights=cover_insights, extra_prompt=extra_prompt, retry=attempt),
                            reference_image=reference)
                    if should_stop():
                        return
                    ai_error = None
                else:
                    log("delivery", "当前海报模型不支持参考图；保留原封面人物并重新排版，不自由生成陌生角色")
            except Exception as exc:
                ai_error = exc
                log("delivery", f"主题海报重绘不可用，保留主题素材排版 — {exc}")
        if image is None:
            with Image.open(cover) as original:
                try:
                    image = compose_poster(ImageOps.exif_transpose(original), title,
                                           existing_cover=True)
                except PosterArtworkRejected as exc:
                    log("delivery", str(exc))
                    if ai_error is None:
                        ai_error = exc
            if image is not None:
                log("delivery", "已借鉴源封面/海报构图，清理可识别旧文字并排版新剧名")
    elif synopsis and "剧情简介待补充" not in synopsis:
        from ..ai_storyboard.routing import image_client, route_label
        try:
            client = image_client()
            log("delivery", f"AI 海报调用：{route_label(client)}")
            image = generate_clean_art(client, lambda attempt: _poster_art_prompt(
                title, synopsis, extra_prompt=extra_prompt, retry=attempt))
            if should_stop():
                return
            ai_error = None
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
        log("delivery", "AI 海报生成失败，改用视频画面制作：先清除画面文字和字幕，再叠加新剧名")
        image = compose_poster(theme, title, clean_video_text=True)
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

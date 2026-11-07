"""Theme-led poster composition with locally rendered, legible display type."""
from __future__ import annotations

import math
from pathlib import Path
import tempfile

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageStat

from .ffmpeg_tools import extract_frame, probe_duration_seconds

SIZE = (900, 1200)


def _font(size):
    candidates = (
        str(Path(__file__).resolve().parents[1] / "assets/fonts/MaShanZheng-Regular.ttf"),
        "/System/Library/Fonts/Supplemental/Songti.ttc",
        "C:/Windows/Fonts/STXINGKA.TTF", "C:/Windows/Fonts/simkai.ttf",
        "C:/Windows/Fonts/simsun.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    )
    for candidate in candidates:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    raise RuntimeError("海报排版需要中文字体，请安装宋体、楷体或 Noto CJK 字体")


def _title_lines(title):
    title = title.strip()
    if not title:
        raise ValueError("海报标题不能为空")
    # Split at a subtitle boundary where possible, otherwise balance 2–3 lines.
    if "：" in title:
        first, second = title.split("：", 1)
        if 2 <= len(first) <= 8 and 1 <= len(second) <= 12:
            width = math.ceil(len(second) / max(1, math.ceil(len(second) / 7)))
            return [first] + [second[i:i + width] for i in range(0, len(second), width)]
    width = min(7, max(4, math.ceil(len(title) / (2 if len(title) <= 14 else 3))))
    return [title[i:i + width] for i in range(0, len(title), width)]


def compose_poster(theme, title, *, existing_cover=False, layout_ready=False):
    """Keep the subject intact; replace an existing cover's title zone.

    Source covers usually reserve the upper part for lettering. Their lower
    artwork supplies the subject, so the previous title never survives a rename.
    """
    original = ImageOps.exif_transpose(theme).convert("RGB")
    if existing_cover:
        original = original.crop((0, round(original.height * .44), original.width, original.height))
    width, height = SIZE
    # The actual artwork fills the canvas. Only glyph shadows/glow are added;
    # there is no title panel, blurred extension, tint or background strip.
    canvas = ImageOps.fit(original, SIZE, method=Image.Resampling.LANCZOS).convert("RGBA")
    lines = _title_lines(title)
    size = min(150, int(280 / len(lines)))
    while size > 30:
        font = _font(size)
        if max(font.getlength(line) for line in lines) <= 790:
            break
        size -= 2
    mask = Image.new("L", SIZE)
    title_top = 55
    for index, line in enumerate(lines):
        lettering = Image.new("L", (width, size * 2))
        ImageDraw.Draw(lettering).text((width / 2, size), line, font=font,
                                      fill=255, anchor="mm")
        lettering = lettering.rotate((3, -2, 2)[index % 3], resample=Image.Resampling.BICUBIC)
        mask.paste(lettering, (0, title_top + index * (size + 8) - size // 2), lettering)
    # Metallic ivory/gold lettering, layered dark extrusion and a soft warm glow.
    glow = mask.filter(ImageFilter.GaussianBlur(10))
    canvas.alpha_composite(Image.composite(Image.new("RGBA", SIZE, (238, 170, 55, 105)),
                                          Image.new("RGBA", SIZE), glow))
    shadow = Image.new("L", SIZE)
    shadow.paste(mask.filter(ImageFilter.MaxFilter(5)), (2, 4))
    canvas.alpha_composite(Image.composite(Image.new("RGBA", SIZE, (61, 28, 10, 255)),
                                          Image.new("RGBA", SIZE), shadow))
    gold = Image.new("RGBA", SIZE)
    gold_draw = ImageDraw.Draw(gold)
    for row in range(height):
        ratio = min(1, max(0, (row - title_top) / 350))
        color = tuple(round(a * (1 - ratio) + b * ratio) for a, b in zip((255, 247, 218), (204, 141, 48)))
        gold_draw.line((0, row, width, row), fill=(*color, 255))
    canvas = Image.composite(gold, canvas, mask)
    return canvas.convert("RGB")


def select_theme_frame(videos, should_stop, log, *, title="", synopsis=""):
    """Sample several scenes; use vision for semantic selection when configured."""
    candidates = []
    videos = list(videos)
    indices = sorted({0, len(videos) // 2, len(videos) - 1})
    with tempfile.TemporaryDirectory(prefix="poster-themes-") as temporary:
        folder = Path(temporary)
        for index in indices:
            video = videos[index]
            duration = probe_duration_seconds(video)
            for fraction in (.12, .48, .78):
                if should_stop():
                    return None
                frame = folder / f"frame-{len(candidates)}.jpg"
                extract_frame(video, frame, max(0, min(duration - .05, duration * fraction)))
                with Image.open(frame) as opened:
                    image = opened.convert("RGB")
                gray = image.resize((160, 100)).convert("L")
                stats = ImageStat.Stat(gray)
                # Prefer well-exposed, detailed scenes over fades and blank frames.
                score = gray.entropy() + stats.stddev[0] / 30 - abs(stats.mean[0] - 125) / 90
                candidates.append((score, frame, image))
        if not candidates:
            raise ValueError("没有可用的海报主题画面")
        selected = max(range(len(candidates)), key=lambda index: candidates[index][0])
        try:
            from ..ai_storyboard.routing import vision_client
            from ..ai_storyboard.generator import _extract_json
            client = vision_client()
            result = _extract_json(client.describe(
                "你是影视海报美术编辑，只输出 JSON。",
                "从按顺序提供的候选帧选择最适合海报的一张。优先主角、多人关系、代表性场景和完整构图。"
                "避免夸张眼睛、畸变、表情包式大特写、字幕遮脸、模糊黑屏。返回 index（从0开始）。"
                f"作品主题：{title}。简介：{synopsis[:1000]}",
                [item[1] for item in candidates[:8]],
            ))
            choice = result.get("index")
            if isinstance(choice, int) and not isinstance(choice, bool) and 0 <= choice < min(8, len(candidates)):
                selected = choice
        except Exception as exc:
            log("delivery", f"海报主题帧使用本地画质筛选 — {exc}")
        return candidates[selected][2]

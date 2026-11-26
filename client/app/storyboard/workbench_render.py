"""Portable PNG renderer when headless Chromium is unavailable or fails."""
from pathlib import Path
import tempfile

from PIL import Image, ImageDraw, ImageFont, ImageOps

WIDTH = 1472
BACKGROUND = "#080d15"
CARD = "#111b29"
TEXT = "#d0dced"
MUTED = "#8fa7c4"
BLUE = "#83b8ff"


def _font(size):
    paths = ("C:/Windows/Fonts/msyh.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",
             "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
             str(Path(__file__).resolve().parents[1] / "assets/fonts/MaShanZheng-Regular.ttf"))
    for path in paths:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    raise RuntimeError("工程图 PNG 渲染需要中文字体")


def _wrap(text, font, width):
    lines = []
    for paragraph in (text or "—").splitlines():
        current = ""
        for char in paragraph:
            if current and font.getlength(current + char) > width:
                lines.append(current)
                current = ""
            current += char
        lines.append(current)
    return lines or ["—"]


def render_episode_png(episode, root, target, should_stop=lambda: False):
    """Render actual frames and descriptions; never invent editor/AI statuses."""
    from .workbench import FIELDS

    body, label, heading = _font(16), _font(17), _font(23)
    columns = (405, 560, 350)
    layouts = []
    for shot in episode["shots"]:
        details = shot["analysis"]
        middle = [(name, _wrap(details.get(key), body, columns[1] - 32))
                  for key, name in FIELDS.items() if key not in ("novel_text", "character_asset")]
        side = [(name, _wrap(details.get(key), body, columns[2] - 32))
                for key, name in (("novel_text", "剧情描述"), ("character_asset", "角色资产"))]
        bound = shot.get('assetReferences', [])
        if bound:
            states = {'complete':'已生成并核对', 'uploaded':'上传参考', 'pending':'原片参考', 'failed':'生成未完成', 'missing':'已缺失'}
            side.append(('镜头绑定资产', _wrap('\n'.join(
                a['name']+' · '+states.get(a.get('status'), '参考') for a in bound), body, columns[2]-32)))
        title_height = 31 * len(_wrap(details.get("segment_title"), heading, 540))
        height = max(650, 64 + title_height + sum(34 + len(lines) * 24 for _, lines in middle),
                     30 + sum(38 + len(lines) * 24 for _, lines in side))
        layouts.append((shot, middle, side, height))
    image = Image.new("RGB", (WIDTH, max(1050, 230 + sum(item[3] + 18 for item in layouts))), BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH, 195), fill="#0c1420")
    draw.text((22, 16), "分镜工作台", font=heading, fill=TEXT)
    draw.text((210, 23), "分镜脚本    素材库    角色资产    交付任务", font=label, fill=BLUE)
    draw.text((1135, 23), "离线交付 · 本地 PNG 渲染", font=body, fill=MUTED)
    draw.line((20, 61, WIDTH - 20, 61), fill="#2a3a50")
    title = f"{episode.get('workTitle') or episode['sourcePath']} · 第{episode['episode']}集"
    draw.text((22, 80), title, font=heading, fill=TEXT)
    draw.text((22, 131), "筛选分镜    镜头 / 人物 / 场景 / 台词", font=label, fill=MUTED)
    draw.text((980, 131), "画面预览    导出分镜数据    打印 / PDF", font=body, fill=BLUE)
    complete = sum(shot.get("analysisStatus") == "complete" for shot in episode["shots"])
    draw.text((22, 174), f"共 {len(layouts)} 个镜头 · {episode['durationMs'] / 1000:.1f} 秒 · 视觉描述完成 {complete}/{len(layouts)}",
              font=body, fill=MUTED)

    def paste_frame(path, box):
        with Image.open(root / path) as frame:
            thumbnail = ImageOps.contain(frame.convert("RGB"), (box[2] - box[0], box[3] - box[1]))
        draw.rectangle(box, fill=BACKGROUND)
        image.paste(thumbnail, (box[0] + (box[2] - box[0] - thumbnail.width) // 2,
                               box[1] + (box[3] - box[1] - thumbnail.height) // 2))

    y = 215
    for shot, middle, side, height in layouts:
        if should_stop():
            return False
        draw.rounded_rectangle((18, y, WIDTH - 18, y + height), radius=9, fill=CARD, outline="#304863")
        paste_frame(shot["previewPath"], (32, y + 18, 437, y + 246))
        draw.text((32, y + 260), "四宫格参考", font=label, fill=TEXT)
        for index, (path, caption) in enumerate(zip(shot["referencePaths"], ("起幅", "动作 A", "动作 B", "结束"))):
            x = 32 + (index % 2) * 207
            top = y + 295 + (index // 2) * 148
            paste_frame(path, (x, top, x + 198, top + 112))
            draw.text((x, top + 116), caption, font=body, fill=MUTED)
        x, top = 460, y + 18
        title_lines = _wrap(shot["analysis"].get("segment_title"), heading, 540)
        for line in title_lines:
            draw.text((x, top), line, font=heading, fill=TEXT)
            top += 31
        draw.text((x, top + 5), f"{shot['startMs'] / 1000:.2f}–{shot['endMs'] / 1000:.2f} 秒", font=body, fill=MUTED)
        top += 45
        for name, lines in middle:
            draw.text((x, top), name, font=label, fill=BLUE)
            top += 30
            for line in lines:
                draw.text((x, top), line, font=body, fill=TEXT)
                top += 24
            top += 4
        x, top = 1050, y + 18
        for name, lines in side:
            draw.text((x, top), name, font=heading, fill=TEXT)
            top += 38
            for line in lines:
                draw.text((x, top), line, font=body, fill=TEXT)
                top += 24
        y += height + 18
    if should_stop():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="engineering-png-", dir=target.parent) as temporary:
        staged = Path(temporary) / "master.png"
        image.save(staged, format="PNG")
        staged.replace(target)
    return True

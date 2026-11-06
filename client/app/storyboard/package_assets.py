"""Work-level handoff files used alongside the video and storyboard exports."""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .ffmpeg_tools import extract_frame, probe_duration_seconds


def read_text(folder, name):
    path = folder / name
    if not path.is_file():
        return ""
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        return data.decode("gb18030").strip()


def export_metadata(source, target, title, videos):
    synopsis = read_text(source, "简介.txt")
    count = read_text(source, "集数.txt") or str(len(videos))
    fallback = f"《{title}》。本次交付包含 {len(videos)} 个源视频，剧情简介待补充。"
    for name, value in (("简介.txt", synopsis or fallback), ("集数.txt", count)):
        path = target / name
        if not path.exists() or (source / name).is_file():
            path.write_text(value + "\n", encoding="utf-8")
    return read_text(target, "简介.txt"), read_text(target, "集数.txt")


def export_poster(source, target, title, synopsis, video, log, should_stop):
    output = target / "海报.jpg"
    if output.exists():
        log("delivery", f"保留已有海报：{output.name}")
        return
    cover = next((path for path in sorted(source.iterdir())
                  if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
                  and path.stem in {"海报", "封面", "交付海报", title}), None)
    if cover:
        with Image.open(cover) as image:
            ImageOps.exif_transpose(image).convert("RGB").save(output, quality=94)
        log("delivery", f"已交付素材海报：{output.name}")
        return
    if synopsis and "剧情简介待补充" not in synopsis:
        from ..ai_storyboard.routing import image_client

        try:
            data = image_client().generate(
                f"创作竖版影视海报，作品名《{title}》，只排版该标题。剧情：{synopsis[:1000]}"
            )
            if should_stop():
                return
            with Image.open(io.BytesIO(data)) as image:
                ImageOps.fit(image.convert("RGB"), (900, 1200)).save(output, quality=94)
            log("delivery", f"AI 海报已生成：{output.name}")
            return
        except Exception as exc:
            log("delivery", f"AI 海报不可用，使用源视频关键帧制作草稿 — {exc}")
    if should_stop():
        return
    frame = target / ".poster-frame.jpg"
    try:
        extract_frame(video, frame, probe_duration_seconds(video) * .25)
        with Image.open(frame) as source_image:
            image = ImageOps.fit(source_image.convert("RGB"), (900, 1200))
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 940, 900, 1200), fill="#141a26")
        font = next((str(path) for path in (
            Path("/System/Library/Fonts/PingFang.ttc"),
            Path("/System/Library/Fonts/STHeiti Medium.ttc"),
            Path("C:/Windows/Fonts/msyh.ttc"),
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        ) if path.is_file()), None)
        if font:
            draw.text((450, 1070), "\n".join(title[i:i + 14] for i in range(0, len(title), 14)),
                      anchor="mm", align="center", font=ImageFont.truetype(font, 52), fill="white")
        image.save(output, quality=94)
    finally:
        frame.unlink(missing_ok=True)
    log("delivery", f"关键帧海报草稿已生成：{output.name}")

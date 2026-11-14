"""Theme-led poster composition with locally rendered, legible display type."""
from __future__ import annotations

import math
import hashlib
import re
from difflib import SequenceMatcher
from pathlib import Path
import tempfile

from PIL import Image, ImageDraw, ImageChops, ImageFilter, ImageFont, ImageOps, ImageStat

from .ffmpeg_tools import extract_frame, probe_duration_seconds

SIZE = (900, 1200)


def _embedded_text(image):
    """Return OCR text and boxes for artwork already carrying visible type."""
    try:
        import numpy as np
        from ..ocr_rename.engine import _get_ocr_engine

        rgb = np.asarray(image.convert("RGB"))
        result = _get_ocr_engine()(rgb[:, :, ::-1].copy())
        boxes = getattr(result, "boxes", None)
        texts = getattr(result, "txts", None)
        scores = getattr(result, "scores", None)
        boxes = [] if boxes is None else boxes
        texts = [] if texts is None else texts
        scores = [] if scores is None else scores
        found = []
        for index, text in enumerate(texts):
            clean = re.sub(r"[^\w\u3400-\u9fff]", "", str(text), flags=re.UNICODE)
            if len(clean) < 2 or (index < len(scores) and float(scores[index]) < .4):
                continue
            if index >= len(boxes):
                continue
            points = boxes[index]
            xs = [float(point[0]) for point in points]
            ys = [float(point[1]) for point in points]
            found.append((clean, (max(0, min(xs)), max(0, min(ys)),
                                  min(image.width, max(xs)), min(image.height, max(ys)))))
        return found
    except Exception:
        # OCR is an optional guard; it must not prevent poster delivery.
        return []


def _same_title(title, recognized):
    wanted = re.sub(r"[^\w\u3400-\u9fff]", "", title, flags=re.UNICODE)
    if len(wanted) < 3:
        return False
    text = "".join(value for value, _ in recognized)
    if wanted in text:
        return True
    matching = SequenceMatcher(None, wanted, text).find_longest_match().size
    return matching >= min(len(wanted), max(4, round(len(wanted) * .55)))


def _is_title_area_text(recognized, image):
    # AI image models occasionally paint a second, garbled title across the
    # upper third. Reject that artwork and use a clean frame from the video.
    return any(y < image.height * .46 and (x2 - x1) >= image.width * .08
               and (y2 - y1) >= image.height * .018
               for _, (x1, y, x2, y2) in recognized)


def _has_overlapping_text(recognized):
    for index, (_, first) in enumerate(recognized):
        ax1, ay1, ax2, ay2 = first
        area_a = max(1, (ax2 - ax1) * (ay2 - ay1))
        for _, second in recognized[index + 1:]:
            bx1, by1, bx2, by2 = second
            overlap_w = max(0, min(ax2, bx2) - max(ax1, bx1))
            overlap_h = max(0, min(ay2, by2) - max(ay1, by1))
            area_b = max(1, (bx2 - bx1) * (by2 - by1))
            if overlap_w * overlap_h / min(area_a, area_b) >= .18:
                return True
    return False


def _font(size, title=""):
    # Prefer expressive CJK display faces when present, with the bundled brush
    # font as the cross-platform fallback. Rotating by title makes adjacent
    # works less templated while remaining stable for the same work.
    candidates = (
        "C:/Windows/Fonts/STXINGKA.TTF", "C:/Windows/Fonts/STXINWEI.TTF",
        "C:/Windows/Fonts/simkai.ttf", "C:/Windows/Fonts/simhei.ttf",
        "/System/Library/Fonts/Supplemental/Songti.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        str(Path(__file__).resolve().parents[1] / "assets/fonts/MaShanZheng-Regular.ttf"),
    )
    start = int.from_bytes(hashlib.sha256(title.encode("utf-8")).digest()[:4], "big") % len(candidates)
    ordered = candidates[start:] + candidates[:start]
    for candidate in ordered:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    raise RuntimeError("海报排版需要中文字体，请安装宋体、楷体或 Noto CJK 字体")


def _segmented_regions(image):
    """PPHumanSeg (OpenCV Zoo, Apache-2.0); all inference remains local."""
    model = Path(__file__).resolve().parents[1] / "assets/models/human_segmentation_pphumanseg_2023mar.onnx"
    if not model.is_file():
        return []
    try:
        import cv2
        import numpy as np
        tensor = np.asarray(image.convert("RGB").resize((192,192)), dtype=np.float32)/127.5-1
        net = cv2.dnn.readNet(str(model))
        net.setInput(tensor.transpose(2,0,1)[None])
        output = net.forward()[0].transpose(1,2,0)
        probabilities = cv2.resize(output, image.size)
        foreground = (probabilities[:,:,1] > .35).astype(np.uint8)
        # Protect contour gaps and details such as hair and fingers.
        foreground = cv2.dilate(foreground, np.ones((21,21), np.uint8))
        count, _, stats, _ = cv2.connectedComponentsWithStats(foreground)
        boxes = []
        for x,y,w,h,area in stats[1:count]:
            if area >= image.width*image.height*.005:
                boxes.append((int(x),int(y),int(x+w),int(y+h)))
        return boxes
    except Exception:
        # A failed local detector never causes another paid generation request.
        return []


def subject_regions(image):
    """Local people/face detection; no cloud service or runtime weight download.

    A conservative central subject area protects stylized characters when the
    photographic detectors miss. Face regions include hair/helmets and torso.
    Coordinates refer to the final artwork, after fitting/cropping.
    """
    width, height = image.size
    boxes = _segmented_regions(image)
    if boxes:
        return [(max(0,x-int(width*.035)), max(0,y-int(min(height*.15,(b-y)*.2))),
                 min(width,r+int(width*.035)), min(height,b+20)) for x,y,r,b in boxes]
    try:
        import cv2
        import numpy as np
        scale = min(1, 520 / max(image.size))
        preview = image.resize((round(width * scale), round(height * scale)))
        rgb = np.asarray(preview.convert("RGB"))
        hog = cv2.HOGDescriptor()
        hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        if rgb.shape[0] >= 128 and rgb.shape[1] >= 64:
            people, _ = hog.detectMultiScale(rgb, winStride=(8, 8), padding=(8, 8), scale=1.08)
            for x, y, w, h in people:
                boxes.append((x / scale, y / scale, (x + w) / scale, (y + h) / scale))
        cascade_path = Path(getattr(cv2.data, "haarcascades", "")) / "haarcascade_frontalface_default.xml"
        if cascade_path.is_file():
            faces = cv2.CascadeClassifier(str(cascade_path)).detectMultiScale(
                cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), scaleFactor=1.1, minNeighbors=4, minSize=(22, 22))
            for x, y, w, h in faces:
                boxes.append(((x - .6*w)/scale, (y - .75*h)/scale,
                              (x + 1.6*w)/scale, min(height, (y + 5*h)/scale)))
    except (ImportError, AttributeError, RuntimeError):
        pass
    if not boxes:
        boxes = [(width * .16, 0, width * .84, height)]
    return [(max(0, int(x-14)), max(0, int(y-14)), min(width, int(r+14)), min(height, int(b+14)))
            for x, y, r, b in boxes]


def title_layout(image, title, protected=None, text_regions=()):
    """Fit the complete title into an empty rectangle, never across a subject."""
    title = title.strip()
    if not title:
        raise ValueError("海报标题不能为空")
    width, height = image.size
    protected = subject_regions(image) if protected is None else protected
    protected = list(protected) + [box for _, box in text_regions]
    margin = 24
    # Rectangle boundaries are determined by subjects, not a fixed title position.
    xs = sorted({margin, width-margin, *(max(margin, min(width-margin, int(v))) for box in protected for v in (box[0], box[2]))})
    ys = sorted({margin, height-margin, *(max(margin, min(height-margin, int(v))) for box in protected for v in (box[1], box[3]))})
    options = []
    for x in xs:
        for right in xs:
            if right-x < 66: continue
            for y in ys:
                for bottom in ys:
                    if bottom-y < 60: continue
                    if any(x < r and right > l and y < b and bottom > t for l,t,r,b in protected): continue
                    # Commercial poster titles read best in one to three
                    # deliberate lines. Avoid character-by-character stacks.
                    for count in range(1, min(3, len(title))+1):
                        chunk = math.ceil(len(title)/count)
                        lines = [title[i:i+chunk] for i in range(0, len(title), chunk)]
                        available_w, available_h = right-x-24, bottom-y-24
                        for size in range(min(150, int(available_h/len(lines))), 17, -2):
                            font = _font(size, title)
                            if max(font.getlength(line) for line in lines)+size*.12 > available_w: continue
                            if len(lines)*(size+8) > available_h: continue
                            # Large lettering first; prefer upper scene space on ties.
                            detail = ImageStat.Stat(image.crop((x,y,right,bottom)).resize((48,48)).convert("L").filter(ImageFilter.FIND_EDGES)).mean[0]
                            score = size - count*4 - y/height*14 - detail*.2
                            options.append((score, (x,y,right,bottom), lines, size))
                            break
    if not options:
        raise ValueError("海报人物周围没有可容纳完整标题的区域，请更换主题画面")
    _, area, lines, size = max(options, key=lambda item:item[0])
    return area, lines, size


def title_mask(image, title, protected=None, text_regions=()):
    area, lines, size = title_layout(image, title, protected, text_regions)
    x,y,right,bottom = area
    tile = Image.new("L", (right-x, bottom-y))
    top = max(12, (tile.height-len(lines)*(size+8))//2)
    font = _font(size, title)
    # A bold, slightly irregular keyline gives the calligraphic display face a
    # more theatrical silhouette without adding a solid title panel.
    stroke_width = max(1, round(size * .035))
    for index, line in enumerate(lines):
        lettering = Image.new("L", tile.size)
        ImageDraw.Draw(lettering).text((tile.width/2, top+index*(size+8)+size/2), line,
                                      font=font, fill=255, anchor="mm",
                                      stroke_width=stroke_width, stroke_fill=255)
        lettering = lettering.rotate((2,-2,1)[index%3], resample=Image.Resampling.BICUBIC)
        tile = ImageChops.lighter(tile, lettering)
    # Clip glow and shadow too: the entire title treatment stays outside subjects.
    mask = Image.new("L", image.size)
    mask.paste(tile, (x,y))
    allowed = Image.new("L", image.size)
    ImageDraw.Draw(allowed).rectangle((x,y,right-1,bottom-1), fill=255)
    return mask, allowed, y


def compose_poster(theme, title, *, existing_cover=False, layout_ready=False):
    original = ImageOps.exif_transpose(theme).convert("RGB")
    width, height = SIZE
    canvas = ImageOps.fit(original, SIZE, method=Image.Resampling.LANCZOS).convert("RGBA")
    text_regions = _embedded_text(canvas)
    if layout_ready and _is_title_area_text(text_regions, canvas):
        if _has_overlapping_text(text_regions):
            raise ValueError("AI 主题画面检测到重叠标题文字，已拒绝并改用干净主题画面")
        if _same_title(title, text_regions):
            return canvas.convert("RGB")
        raise ValueError("AI 主题画面检测到与作品标题不符的内嵌文字，已改用干净主题画面")
    # If an input cover already contains this work's title, keep its original
    # typography. OCR regions also reserve space so any new title cannot cover
    # unrelated credits or subtitles.
    if _same_title(title, text_regions):
        return canvas.convert("RGB")
    try:
        mask, allowed, title_top = title_mask(canvas, title, text_regions=text_regions)
    except ValueError:
        # No collision-free title area exists: preserve the image without
        # placing lettering over a face, existing text, or the main artwork.
        return canvas.convert("RGB")
    # Pick a contrasting title accent from the artwork's overall color mood.
    sample = ImageStat.Stat(canvas.convert("RGB").resize((40, 40)))
    red, green, blue = sample.mean
    if red > green + 22 and blue > green + 16:
        light, accent = (255, 241, 247), (244, 91, 158)  # romantic magenta
    elif blue > red + 22 and blue > green + 12:
        light, accent = (242, 251, 255), (75, 192, 232)  # cool cinematic cyan
    elif green > red + 18 and green > blue + 8:
        light, accent = (250, 255, 233), (180, 206, 70)  # fantasy jade
    else:
        light, accent = (255, 247, 218), (222, 145, 44)  # classic warm gold
    # The lettering sits directly on the artwork: metallic color, bold outline,
    # dimensional shadow and a soft glow, never a solid color banner.
    glow = ImageChops.multiply(mask.filter(ImageFilter.GaussianBlur(10)), allowed)
    canvas.alpha_composite(Image.composite(Image.new("RGBA", SIZE, (*accent, 105)),
                                          Image.new("RGBA", SIZE), glow))
    shadow = Image.new("L", SIZE)
    shadow.paste(mask.filter(ImageFilter.MaxFilter(7)), (3, 5))
    shadow = ImageChops.multiply(shadow, allowed)
    canvas.alpha_composite(Image.composite(Image.new("RGBA", SIZE, (61, 28, 10, 255)),
                                          Image.new("RGBA", SIZE), shadow))
    gold = Image.new("RGBA", SIZE)
    gold_draw = ImageDraw.Draw(gold)
    for row in range(height):
        ratio = min(1, max(0, (row - title_top) / 350))
        color = tuple(round(a * (1 - ratio) + b * ratio) for a, b in zip(light, accent))
        gold_draw.line((0, row, width, row), fill=(*color, 255))
    canvas = Image.composite(gold, canvas, mask)
    return canvas.convert("RGB")


def select_theme_frame(videos, should_stop, log, *, title="", synopsis="", on_ai_failure=lambda _exc: None):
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
            from ..ai_storyboard.retry import run_model_task, single_attempt
            client = single_attempt(client)
            def action():
                result = _extract_json(client.describe(
                "你是影视海报美术编辑，只输出 JSON。",
                "从按顺序提供的候选帧选择最适合海报的一张。优先主角、多人关系、代表性场景和完整构图。"
                "避免夸张眼睛、畸变、表情包式大特写、字幕遮脸、模糊黑屏。返回 index（从0开始）。"
                f"作品主题：{title}。简介：{synopsis[:1000]}",
                [item[1] for item in candidates[:8]],
                ))
                choice = result.get("index")
                if not isinstance(choice, int) or isinstance(choice, bool) or not 0 <= choice < min(8, len(candidates)):
                    raise ValueError("海报主题帧选择序号无效")
                return choice
            selected = run_model_task(action, label="海报主题帧视觉筛选", log=log, should_stop=should_stop)[0]
        except Exception as exc:
            on_ai_failure(exc)
            log("delivery", f"海报主题帧使用本地画质筛选 — {exc}")
        return candidates[selected][2]

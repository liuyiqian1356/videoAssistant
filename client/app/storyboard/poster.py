"""Theme-led poster composition with locally rendered, legible display type."""
from __future__ import annotations

import math
import colorsys
import hashlib
import random
import re
from difflib import SequenceMatcher
from pathlib import Path
import tempfile

from PIL import Image, ImageDraw, ImageChops, ImageFilter, ImageFont, ImageOps, ImageStat

from .ffmpeg_tools import extract_frame, probe_duration_seconds

SIZE = (900, 1200)


class PosterArtworkRejected(ValueError):
    """Generated artwork has text across a face and needs a new image."""


def _poster_rng(image, title):
    thumb = image.convert("RGB").resize((16, 16), Image.Resampling.BILINEAR)
    seed = hashlib.blake2b(title.encode("utf-8") + thumb.tobytes(), digest_size=8).digest()
    return random.Random(int.from_bytes(seed, "big"))


def _luminance(color):
    channels = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
                for value in (component / 255 for component in color)]
    return sum(weight * channel for weight, channel in zip((.2126, .7152, .0722), channels))


def _contrast(first, second):
    light, dark = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (light + .05) / (dark + .05)


def _title_colors(image, mask, title):
    """Vary the artwork's dominant hue while keeping the headline readable."""
    rgb = image.convert("RGB")
    palette_image = rgb.resize((64, 64), Image.Resampling.BILINEAR).quantize(colors=10)
    palette = palette_image.getpalette()
    colors = sorted(palette_image.getcolors() or [], reverse=True)
    swatches = [(count, tuple(palette[index * 3:index * 3 + 3])) for count, index in colors]
    colored = [(count, color) for count, color in swatches
               if colorsys.rgb_to_hls(*(component / 255 for component in color))[2] >= .14]
    base = max(colored or swatches, key=lambda item: item[0])[1]
    hue, _, saturation = colorsys.rgb_to_hls(*(component / 255 for component in base))
    rng = _poster_rng(rgb, title)
    hue = (hue + rng.uniform(-.025, .025)) % 1
    saturation = min(.88, max(.08 if saturation < .14 else .28, saturation + rng.uniform(-.08, .08)))
    background = tuple(round(channel) for channel in ImageStat.Stat(rgb, mask=mask).mean)

    def tone(value):
        return tuple(round(component * 255) for component in colorsys.hls_to_rgb(hue, value, saturation))

    def readable_pair(first, second, direction):
        pair = (tone(first), tone(second))
        for step in range(15):
            shift = direction * step * .025
            pair = (tone(min(.97, max(.06, first + shift))),
                    tone(min(.97, max(.06, second + shift))))
            if min(_contrast(pair[0], background), _contrast(pair[1], background)) >= 3.3:
                break
        return pair

    light = readable_pair(rng.uniform(.77, .86), rng.uniform(.68, .77), 1)
    dark = readable_pair(rng.uniform(.19, .28), rng.uniform(.27, .35), -1)
    top, bottom = max((light, dark), key=lambda pair: min(_contrast(pair[0], background),
                                                           _contrast(pair[1], background)))
    outline = (22, 24, 31, 240) if _luminance(top) > .42 else (250, 246, 235, 245)
    shadow = (18, 20, 26, 140) if _luminance(top) > .42 else (247, 239, 225, 110)
    return top, bottom, outline, shadow


def _embedded_text(image, *, min_chars=2, min_score=.4):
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
            if len(clean) < min_chars or (index < len(scores) and float(scores[index]) < min_score):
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
    # Catch small, separately rendered title lines as well as a large title.
    return any(y1 < image.height * .46 and (x2 - x1) >= image.width * .025
               and (y2 - y1) >= image.height * .008
               for _, (x1, y1, x2, y2) in recognized)


def _boxes_overlap(first, second):
    x1, y1, x2, y2 = first
    a1, b1, a2, b2 = second
    intersection = max(0, min(x2, a2) - max(x1, a1)) * max(0, min(y2, b2) - max(y1, b1))
    area = max(1, (x2 - x1) * (y2 - y1))
    return intersection / area >= .08


def _cover_text_too_large(recognized, image):
    """Large cover lettering cannot be removed without damaging the artwork."""
    canvas_area = image.width * image.height
    text_area = 0
    for _, (x1, y1, x2, y2) in recognized:
        width, height = x2 - x1, y2 - y1
        area = width * height
        text_area += area
        if area >= canvas_area * .045 or (width >= image.width * .5 and height >= image.height * .055):
            return True
    return text_area >= canvas_area * .12


def clean_reference_lettering(image, *, preserve_faces=True, min_chars=2, min_score=.4):
    """Remove source-cover typography from the image sent to the art model.

    The original cover is never changed. AI reference preparation protects
    faces; the local fallback removes all OCR text before adding a new title.
    """
    original = ImageOps.exif_transpose(image).convert("RGB")
    recognized = _embedded_text(original, min_chars=min_chars, min_score=min_score)
    if not recognized:
        return original, 0
    try:
        import cv2
        import numpy as np

        protected = face_regions(original) if preserve_faces else ()
        mask = np.zeros((original.height, original.width), dtype=np.uint8)
        count = 0
        pad_x = max(5, round(original.width * (.008 if preserve_faces else .018)))
        pad_y = max(5, round(original.height * (.008 if preserve_faces else .02)))
        for _, box in recognized:
            if any(_boxes_overlap(box, face) for face in protected):
                continue
            x1, y1, x2, y2 = box
            left, top = max(0, int(x1) - pad_x), max(0, int(y1) - pad_y)
            right, bottom = min(original.width - 1, int(x2) + pad_x), min(original.height - 1, int(y2) + pad_y)
            cv2.rectangle(mask, (left, top), (right, bottom), 255, -1)
            count += 1
        if not count:
            return original, 0
        cleaned = cv2.inpaint(np.asarray(original), mask, 9, cv2.INPAINT_TELEA)
        return Image.fromarray(cleaned).convert("RGB"), count
    except Exception as exc:
        if preserve_faces:
            return original, 0
        raise RuntimeError(f"无法清理参考封面的文字：{exc}") from exc


def _erase_embedded_title(image, recognized):
    """Remove AI-painted title lettering so the real headline can be typeset."""
    title_boxes = [(text, box) for text, box in recognized
                   if box[1] < image.height * .46 and (box[2] - box[0]) >= image.width * .02]
    if not title_boxes:
        return image, recognized
    faces = face_regions(image)
    if any(_boxes_overlap(box, face) for _, box in title_boxes for face in faces):
        raise PosterArtworkRejected("AI 海报内嵌文字遮挡脸部，需要重新生成主题画面")
    try:
        import cv2
        import numpy as np

        rgb = np.asarray(image.convert("RGB"))
        mask = np.zeros(rgb.shape[:2], dtype=np.uint8)
        excluded = []
        pad_x, pad_y = max(5, round(image.width * .014)), max(4, round(image.height * .008))
        for text, (x1, y1, x2, y2) in title_boxes:
            left, top = max(0, int(x1 - pad_x)), max(0, int(y1 - pad_y))
            right, bottom = min(image.width - 1, int(x2 + pad_x)), min(image.height - 1, int(y2 + pad_y))
            cv2.rectangle(mask, (left, top), (right, bottom), 255, thickness=-1)
            excluded.append((text, (left, top, right + 1, bottom + 1)))
        clean = cv2.inpaint(rgb, mask, 9, cv2.INPAINT_TELEA)
        remaining = [(text, box) for text, box in recognized
                     if not any(_boxes_overlap(box, erased) for _, erased in excluded)]
        return Image.fromarray(clean).convert("RGBA"), remaining
    except Exception as exc:
        raise ValueError(f"无法清理 AI 海报中的小标题文字 — {exc}") from exc


def _font(size, title=""):
    # Use a readable xingkai face consistently. The bundled brush face keeps
    # the same direction on Windows installations without the system font.
    mac_xingkai = sorted(Path("/System/Library/AssetsV2/com_apple_MobileAsset_Font8").glob("*/AssetData/Xingkai.ttc"))
    candidates = ["C:/Windows/Fonts/STXINGKA.TTF", "C:/Windows/Fonts/STXINGKA.TTC",
                  *(str(path) for path in mac_xingkai),
                  str(Path(__file__).resolve().parents[1] / "assets/fonts/MaShanZheng-Regular.ttf")]
    for candidate in candidates:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    raise RuntimeError("海报排版需要行书字体，请检查程序内置字体文件")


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


def face_regions(image):
    """Reserve heads and hair; poster lettering may cross clothing or lower body."""
    width, height = image.size
    bodies = _segmented_regions(image)
    if bodies:
        return [(max(0, x - int(width * .035)), max(0, y - int(height * .045)),
                 min(width, right + int(width * .035)),
                 min(height, y + max(int(height * .18), int((bottom - y) * .43))))
                for x, y, right, bottom in bodies]
    # When segmentation is unavailable, reserve the usual portrait head band
    # across the canvas. The lower body remains available for a full title.
    return [(0, int(height * .16), width, int(height * .62))]


def _title_line_options(title):
    if len(title) > 8:
        middle = len(title) // 2
        return [[title[:middle], title[middle:]]]
    options = []
    for count in range(1, min(3, len(title)) + 1):
        chunk = math.ceil(len(title) / count)
        options.append([title[index:index + chunk] for index in range(0, len(title), chunk)])
    return options


def _title_block_top(tile_height, line_count, size):
    top = max(12, (tile_height - line_count * (size + 8)) // 2)
    if line_count == 1:
        room_below = max(0, tile_height - top - (size + 8) - 8)
        top += min(round(size * .22), room_below)
    return top


def title_layout(image, title, protected=None, text_regions=()):
    """Fit the complete title without covering a face or existing lettering."""
    title = title.strip()
    if not title:
        raise ValueError("海报标题不能为空")
    width, height = image.size
    rng = _poster_rng(image, title)
    preferred_size = rng.randint(round(width * .09), round(width * .13))
    protected = face_regions(image) if protected is None else protected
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
                    # Keep the headline out of the visual center. Prefer open
                    # edge zones (top, bottom, or either side) after faces and
                    # detected lettering have been excluded.
                    center_x = (x + right) / 2 / width
                    center_y = (y + bottom) / 2 / height
                    if .35 <= center_x <= .65 and .35 <= center_y <= .65:
                        continue
                    # Longer titles use two balanced lines, with the lower
                    # line taking the extra character when the count is odd.
                    for lines in _title_line_options(title):
                        count = len(lines)
                        available_w, available_h = right-x-24, bottom-y-24
                        for size in range(min(preferred_size, int(available_h/len(lines))), 37, -2):
                            font = _font(size, title)
                            if max(font.getlength(line) for line in lines)+size*.12 > available_w: continue
                            if len(lines)*(size+8) > available_h: continue
                            # Favor legibility, then edge placement and a
                            # quieter background area.
                            detail = ImageStat.Stat(image.crop((x,y,right,bottom)).resize((48,48)).convert("L").filter(ImageFilter.FIND_EDGES)).mean[0]
                            edge_distance = min(center_x, 1-center_x, center_y, 1-center_y)
                            edge_bonus = (0.5 - edge_distance) * 24
                            score = size - count*4 - detail*.2 + edge_bonus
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
    top = _title_block_top(tile.height, len(lines), size)
    font = _font(size, title)
    # A thin stroke preserves the inner gaps and brush detail of the glyphs.
    stroke_width = max(1, round(size * .008))
    for index, line in enumerate(lines):
        lettering = Image.new("L", tile.size)
        ImageDraw.Draw(lettering).text((tile.width/2, top+index*(size+8)+size/2), line,
                                      font=font, fill=255, anchor="mm",
                                      stroke_width=stroke_width, stroke_fill=255)
        tile = ImageChops.lighter(tile, lettering)
    # Clip glow and shadow too: the entire title treatment stays outside subjects.
    mask = Image.new("L", image.size)
    mask.paste(tile, (x,y))
    allowed = Image.new("L", image.size)
    ImageDraw.Draw(allowed).rectangle((x,y,right-1,bottom-1), fill=255)
    return mask, allowed, y


def compose_poster(theme, title, *, existing_cover=False, layout_ready=False, clean_video_text=False):
    original = ImageOps.exif_transpose(theme).convert("RGB")
    width, height = SIZE
    canvas = ImageOps.fit(original, SIZE, method=Image.Resampling.LANCZOS).convert("RGBA")
    if existing_cover:
        recognized = _embedded_text(canvas)
        if _cover_text_too_large(recognized, canvas):
            raise PosterArtworkRejected("参考封面旧文字覆盖过大，无法自然清理，改从视频画面重新制作")
        # A fallback based on a source cover must remove its old headline,
        # including lower captions, before the replacement title is drawn.
        # AI artwork follows a separate guarded path because text over a face
        # should instead trigger regeneration.
        for _ in range(2):
            cleaned, removed = clean_reference_lettering(canvas, preserve_faces=False)
            if not removed:
                break
            canvas = cleaned.convert("RGBA")
    if clean_video_text:
        # Fallback frames may contain dialogue captions at different heights.
        # Clear every OCR-visible text region before applying the new drama title.
        for _ in range(2):
            cleaned, removed = clean_reference_lettering(
                canvas, preserve_faces=False, min_chars=1, min_score=.2)
            if not removed:
                break
            canvas = cleaned.convert("RGBA")
    text_regions = _embedded_text(canvas, min_chars=1, min_score=.2) if clean_video_text else _embedded_text(canvas)
    if layout_ready and _is_title_area_text(text_regions, canvas):
        # The image model may draw a tiny, garbled copy of the title. Never
        # treat AI-painted lettering as finished poster typography: clear it
        # from the scene, then typeset the actual headline below.
        canvas, text_regions = _erase_embedded_title(canvas, text_regions)
    # For non-cover artwork, preserve a matching existing title. Source covers
    # have already had their old lettering removed above.
    if not existing_cover and not layout_ready and _same_title(title, text_regions):
        return canvas.convert("RGB")
    if not clean_video_text and not existing_cover and not layout_ready and any(
        box[1] > canvas.height * .6 for _, box in text_regions
    ):
        # Video frames often carry subtitles. They are small enough to clean
        # locally, unlike a source cover with a huge promotional headline.
        cleaned, removed = clean_reference_lettering(canvas, preserve_faces=True)
        if removed:
            canvas = cleaned.convert("RGBA")
            text_regions = _embedded_text(canvas)
    try:
        mask, allowed, title_top = title_mask(canvas, title, text_regions=text_regions)
    except ValueError:
        # No collision-free title area exists: preserve the image without
        # placing lettering over a face, existing text, or the main artwork.
        return canvas.convert("RGB")
    top_color, bottom_color, outline_color, shadow_color = _title_colors(canvas, mask, title)
    # Keep the calligraphic strokes crisp. A narrow dark keyline separates
    # light lettering from windows and highlights without merging glyphs.
    outline = ImageChops.subtract(mask.filter(ImageFilter.MaxFilter(5)), mask)
    outline = ImageChops.multiply(outline, allowed)
    canvas.alpha_composite(Image.composite(Image.new("RGBA", SIZE, outline_color),
                                          Image.new("RGBA", SIZE), outline))
    shadow = Image.new("L", SIZE)
    shadow.paste(mask.filter(ImageFilter.MaxFilter(3)), (2, 3))
    shadow = ImageChops.multiply(shadow, allowed)
    canvas.alpha_composite(Image.composite(Image.new("RGBA", SIZE, shadow_color),
                                          Image.new("RGBA", SIZE), shadow))
    lettering_fill = Image.new("RGBA", SIZE)
    lettering_draw = ImageDraw.Draw(lettering_fill)
    for row in range(height):
        ratio = min(1, max(0, (row - title_top) / 350))
        color = tuple(round(a * (1 - ratio) + b * ratio) for a, b in zip(top_color, bottom_color))
        lettering_draw.line((0, row, width, row), fill=(*color, 255))
    canvas = Image.composite(lettering_fill, canvas, mask)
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
            selected = run_model_task(action, label="海报主题帧视觉筛选", log=log,
                                      should_stop=should_stop, model_client=client)[0]
        except Exception as exc:
            on_ai_failure(exc)
            log("delivery", f"海报主题帧使用本地画质筛选 — {exc}")
        return candidates[selected][2]

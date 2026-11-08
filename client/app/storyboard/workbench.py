"""Portable storyboard package with an offline preview for each episode."""
from __future__ import annotations

import hashlib
import html
import json
import shutil
import tempfile
from pathlib import Path
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor

from ..ai_storyboard import config as ai_config

from ..browser_capture import capture_png, serve_directory
from .ffmpeg_tools import extract_frame
from .vision_analysis import analyze_shot, VisionAnalysisFailed
from .workbench_ui import TOOLBAR_CSS, TOOLBAR_SCRIPT, toolbar_html, extra_panels


FIELDS = {
    "shot_summary": "镜头概述", "prompt": "提示词", "dialogue": "台词／画面文字",
    "ambient_sound": "环境音", "music": "配乐", "novel_text": "剧情描述",
    "character_asset": "角色资产", "motion_level": "运动幅度",
}


def export_episode(root, number, video, analysis, client, log, should_stop, *, title="", previous=None):
    with video.open("rb") as source:
        fingerprint = hashlib.file_digest(source, "sha256").hexdigest()
    folder = f"episode-{number:04d}"
    duration = analysis.duration
    shots = []
    for index, percent in enumerate((25, 75), start=1):
        if should_stop():
            return None
        anchor = duration * percent / 100
        start, end = max(0, anchor - 2), min(duration, anchor + 2)
        cache = root / "cache" / folder / fingerprint[:20] / f"shot-{index}"
        cache.mkdir(parents=True, exist_ok=True)

        frames = {"preview": anchor, "reference-start": start,
                  "reference-action-a": start + (end - start) / 3,
                  "reference-action-b": start + (end - start) * 2 / 3,
                  "reference-end": end}
        for name, time in frames.items():
            if should_stop():
                return None
            if not (cache / f"{name}.jpg").is_file():
                extract_frame(video, cache / f"{name}.jpg", min(time, max(0, duration - 0.05)))
        evidence = " ".join(dict.fromkeys(
            scene.ocr_text.strip() for scene in analysis.scenes
            if scene.start < end and scene.end > start and scene.ocr_text.strip()
            and not scene.ocr_text.startswith("<OCR failed:")
        ))
        transcript = " ".join(
            segment.text for segment in analysis.transcript if segment.start < end and segment.end > start
        )
        details = {key: "" for key in FIELDS}
        details["segment_title"] = f"第{number}集 · 镜头 {index:02d}"
        details["dialogue"] = transcript or evidence
        shots.append({
            "index": index, "anchorPercent": percent, "anchorMs": round(anchor * 1000),
            "startMs": round(start * 1000), "endMs": round(end * 1000),
            "previewPath": (cache / "preview.jpg").relative_to(root).as_posix(),
            "referencePaths": [(cache / f"{name}.jpg").relative_to(root).as_posix()
                               for name in frames if name != "preview"],
            "analysis": details, "metrics": {},
        })

    if previous and previous.get("sourceFingerprint") == fingerprint:
        old_shots = {s["index"]: s for s in previous["shots"]}
        for shot in shots:
            old = old_shots.get(shot["index"], {})
            if old.get("analysisStatus") == "complete":
                shot["analysis"] = old["analysis"]
                shot["analysisStatus"] = "complete"
                for field in ("analysisRoute", "analysisAttempts"):
                    if field in old:
                        shot[field] = old[field]

    if client is not None and not should_stop():
        def enrich(shot):
            if shot.get("analysisStatus") == "complete":
                return
            if should_stop():
                return
            try:
                details = shot["analysis"]
                prompt = (
                    f'镜头 {shot["index"]}，起止时间 {shot["startMs"] / 1000:.2f}–{shot["endMs"] / 1000:.2f} 秒。'
                    f'画面文字或字幕参考：{details["dialogue"][:1500]}。'
                    "图片依次为起幅、动作A、动作B、结束。"
                    "返回 JSON，包含 segment_title, shot_summary, prompt, novel_text, character_asset, motion_level。"
                    "写清人物外形和衣着、场景、道具及前后动作变化，无法确认的内容留空。每个字段不超过200字。"
                )
                frames = [root / path for path in shot["referencePaths"]]
                route = getattr(client, "route_info", None)
                if isinstance(route, dict):
                    shot["analysisRoute"] = dict(route)
                result = analyze_shot(client, prompt, frames, log, should_stop,
                                      f'{video.name} 镜头 {shot["index"]}')
                if result is None:
                    return
                enriched, shot["analysisAttempts"] = result
                for key in details.keys() - {"dialogue", "ambient_sound", "music"}:
                    if isinstance(enriched.get(key), str) and enriched[key].strip():
                        details[key] = enriched[key].strip()
                shot["analysisStatus"] = "complete"
            except Exception as exc:
                shot["analysisStatus"] = "failed"
                shot["analysisError"] = str(exc)[:1000]
                shot["analysisAttempts"] = getattr(exc, "attempts", 1)
                log("delivery", f'{video.name} 镜头 {shot["index"]}：视觉分析失败 — {exc}')

        concurrency = int(ai_config.settings().get("vision_concurrency", 3))
        with ThreadPoolExecutor(max_workers=max(1, min(concurrency, len(shots)))) as pool:
            list(pool.map(enrich, shots))
    else:
        for shot in shots:
            shot.setdefault("analysisStatus", "unavailable")

    if should_stop():
        return None
    episode = {
        "episode": number, "workTitle": title, "sourcePath": video.name, "sourceFingerprint": fingerprint,
        "durationMs": round(duration * 1000), "segmentTitle": shots[0]["analysis"]["segment_title"],
        "shots": shots,
    }
    page = root / "render" / folder / "page.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(_episode_html(episode), encoding="utf-8")
    png = page.with_name("master.png")
    rendered = False
    try:
        ready = """(() => {
          if (document.fonts.status !== 'loaded') return false;
          window.__captureImageRetries ||= new WeakMap();
          return Array.from(document.images).every(img => {
            if (img.complete && img.naturalWidth) return true;
            if (img.complete && !img.naturalWidth) {
              const attempts = window.__captureImageRetries.get(img) || 0;
              if (attempts < 2) {
                window.__captureImageRetries.set(img, attempts + 1);
                const url = new URL(img.src);
                url.searchParams.set('capture_retry', attempts + 1);
                img.src = url.href;
              }
            }
            return false;
          });
        })()"""
        with serve_directory(root) as base:
            rendered = capture_png(base + "/" + quote(page.relative_to(root).as_posix()), png,
                                   should_stop, ready=ready, full_page=True)
        episode["renderBackend"] = "browser"
    except Exception as exc:
        log("delivery", f"{video.name}：浏览器渲染失败，改用本地工程图渲染 — {exc}")
        from .workbench_render import render_episode_png
        rendered = render_episode_png(episode, root, png, should_stop)
        episode["renderBackend"] = "local"
        episode["renderError"] = str(exc)
    if rendered and not should_stop():
        published = root.parent / f"AI分镜工程图_第{number:04d}集.png"
        with tempfile.TemporaryDirectory(dir=root.parent) as temporary:
            staged = Path(temporary) / published.name
            shutil.copyfile(png, staged)
            staged.replace(published)
        episode["renderPath"] = png.relative_to(root).as_posix()
        log("delivery", f"{video.name}：工程图 PNG 已生成：{published}")
    if should_stop():
        return None
    if not rendered:
        raise RuntimeError("工程图 PNG 未生成")
    return episode


def _episode_html(episode):
    cards = []
    for shot in episode["shots"]:
        details = shot["analysis"]
        preview = quote(shot["previewPath"])
        grid = "".join(
            f'<figure><img src="../../{quote(path)}" alt="{label}"><figcaption>{label}</figcaption></figure>'
            for path, label in zip(shot["referencePaths"], ("起幅", "动作 A", "动作 B", "结束"))
        )
        rows = "".join(
            f"<dt>{label}</dt><dd>{html.escape(details[key] or '—')}</dd>"
            for key, label in FIELDS.items() if key not in {"novel_text", "character_asset"}
        )
        cards.append(f'''<article data-shot="{shot['index']}">
<section><img class="preview" src="../../{preview}" alt="镜头预览"><h3>四宫格参考</h3><div class="grid">{grid}</div></section>
<section><h2>{html.escape(details["segment_title"])}</h2>
<p>{shot["startMs"] / 1000:.2f}–{shot["endMs"] / 1000:.2f} 秒 · {shot["anchorPercent"]}% 取样</p><dl>{rows}</dl></section>
<aside><h3>剧情描述</h3><p>{html.escape(details["novel_text"] or '—')}</p>
<h3>角色资产</h3><p>{html.escape(details["character_asset"] or '—')}</p></aside></article>''')
    episode_data = json.dumps(episode, ensure_ascii=False).replace("<", "\\u003c")
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>第{episode["episode"]}集 · 分镜工程图</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#080d15;color:#c3cddd;font:15px/1.55 system-ui,sans-serif}}
header,main{{max-width:1440px;margin:auto;padding:18px}} header{{border-bottom:1px solid #27364e}}
h1,h2,h3{{color:#e7eef8;margin:0 0 10px}} a,dt{{color:#81b5ff}}
article{{display:grid;grid-template-columns:1fr 1.35fr .8fr;gap:18px;background:#111b29;border:1px solid #304863;
border-radius:10px;padding:16px;margin-bottom:16px}} article>*{{min-width:0}}
img{{width:100%;aspect-ratio:16/9;object-fit:contain;background:#080d15;border-radius:5px}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:8px}} figure{{margin:0}} figcaption{{font-size:12px}}
dt{{font-weight:700}} dd{{margin:0 0 10px;white-space:pre-wrap;overflow-wrap:anywhere}}
aside{{background:#0b1422;border-radius:7px;padding:14px}} aside p{{white-space:pre-wrap;overflow-wrap:anywhere}}
@media(max-width:800px){{article{{grid-template-columns:1fr}}}}
{TOOLBAR_CSS}
</style></head><body>{toolbar_html(episode)}
<main id="storyboard-view" class="view-panel">{''.join(cards)}</main>{extra_panels(episode)}
<script type="application/json" id="episode-data">{episode_data}</script>
<script>{TOOLBAR_SCRIPT}</script></body></html>'''


def export_index(root: Path, title: str, episodes: list) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    data = {"schemaVersion": "1.0", "generator": {"name": "AI分镜工程图", "quality": "preview"},
            "pageCount": len(episodes), "episodes": episodes}
    (root / "storyboard-workbench.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    links = "".join(
        f'<li><a href="render/episode-{item["episode"]:04d}/page.html">'
        f'第{item["episode"]}集 · {html.escape(item["sourcePath"])}</a>'
        + (f' · <a href="{quote(item["renderPath"])}">PNG</a>' if "renderPath" in item else "")
        + "</li>" for item in episodes
    )
    path = root / "index.html"
    path.write_text(f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>分镜工程图</title>'
                    f'<h1>{html.escape(title)} · 分镜工程图</h1><ol>{links}</ol></html>', encoding="utf-8")
    return path

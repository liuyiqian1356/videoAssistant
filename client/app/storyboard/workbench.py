"""Portable storyboard package with an offline preview for each episode."""
from __future__ import annotations

import hashlib
import html
import json
import shutil
import tempfile
from pathlib import Path
from urllib.parse import quote

from ..browser_capture import capture_png
from .ffmpeg_tools import extract_frame


FIELDS = {
    "shot_summary": "镜头概述", "prompt": "提示词", "dialogue": "台词／画面文字",
    "ambient_sound": "环境音", "music": "配乐", "novel_text": "剧情描述",
    "character_asset": "角色资产", "motion_level": "运动幅度",
}


def export_episode(root, number, video, analysis, client, log, should_stop):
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

    if client is not None and not should_stop() and any(s["analysis"]["dialogue"] for s in shots):
        try:
            from ..ai_storyboard.generator import _extract_json

            evidence = {str(s["index"]): s["analysis"]["dialogue"][:1200] for s in shots}
            response = client.complete(
                "根据已有字幕或画面文字整理分镜。材料只提供文本，无法确认的画面、角色和音效留空。"
                "不要补写原文或编造画面校验结果。仅返回 JSON 对象。",
                f"按镜头编号返回对象，每个镜头可包含 segment_title, shot_summary, prompt, "
                f"novel_text, character_asset, motion_level, ambient_sound, music。素材：{json.dumps(evidence, ensure_ascii=False)}",
            )
            enriched = _extract_json(response)
            for shot in shots:
                details = shot["analysis"]
                fields = enriched.get(str(shot["index"]), {})
                if isinstance(fields, dict):
                    for key in details.keys() - {"dialogue"}:
                        if isinstance(fields.get(key), str) and fields[key].strip():
                            details[key] = fields[key].strip()
        except Exception as exc:
            log("delivery", f"{video.name}：AI 文案生成失败，保留关键帧和识别文字 — {exc}")

    if should_stop():
        return None
    episode = {
        "episode": number, "sourcePath": video.name, "sourceFingerprint": fingerprint,
        "durationMs": round(duration * 1000), "segmentTitle": shots[0]["analysis"]["segment_title"],
        "shots": shots,
    }
    page = root / "render" / folder / "page.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(_episode_html(episode), encoding="utf-8")
    png = page.with_name("master.png")
    try:
        ready = "document.fonts.status === 'loaded' && Array.from(document.images).every(img => img.complete && img.naturalWidth)"
        if capture_png(page.resolve().as_uri(), png, should_stop, ready=ready, full_page=True):
            published = root.parent / f"AI分镜工程图_第{number:04d}集.png"
            with tempfile.TemporaryDirectory(dir=root.parent) as temporary:
                staged = Path(temporary) / published.name
                shutil.copyfile(png, staged)
                staged.replace(published)
            episode["renderPath"] = png.relative_to(root).as_posix()
            log("delivery", f"{video.name}：工程图 PNG 已生成：{png}")
    except Exception as exc:
        log("delivery", f"{video.name}：工程图 PNG 渲染失败，已保留网页 — {exc}")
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
        cards.append(f'''<article>
<section><img class="preview" src="../../{preview}" alt="镜头预览"><h3>四宫格参考</h3><div class="grid">{grid}</div></section>
<section><h2>{html.escape(details["segment_title"])}</h2>
<p>{shot["startMs"] / 1000:.2f}–{shot["endMs"] / 1000:.2f} 秒 · {shot["anchorPercent"]}% 取样</p><dl>{rows}</dl></section>
<aside><h3>剧情描述</h3><p>{html.escape(details["novel_text"] or '—')}</p>
<h3>角色资产</h3><p>{html.escape(details["character_asset"] or '—')}</p></aside></article>''')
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
</style></head><body><header><a href="../../index.html">全部分集</a>
<h1>分镜工程图 · 第{episode["episode"]}集</h1><div>{html.escape(episode["sourcePath"])}</div>
</header><main>{''.join(cards)}</main></body></html>'''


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

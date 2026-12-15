"""Portable storyboard package with an offline preview for each episode."""
from __future__ import annotations

import hashlib
import html
import json
import shutil
import tempfile
import threading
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


def scene_spans(analysis):
    """Keep scene boundaries where possible, with at least two seconds per shot."""
    duration = analysis.duration
    if duration <= 0:
        raise ValueError("无有效视频时长")
    boundaries = [0.0]
    for scene in sorted(analysis.scenes, key=lambda row: row.start):
        value = float(scene.start)
        if value-boundaries[-1] >= 2 and duration-value >= 2:
            boundaries.append(value)
    boundaries.append(duration)
    return list(zip(boundaries, boundaries[1:]))


_BROWSER_FAILURES = {}
_VISION_LOCK=threading.Lock()


def screen_text_for_span(scenes, start_ms, end_ms):
    lines = []
    for scene in scenes:
        if round(scene.start * 1000) >= end_ms or round(scene.end * 1000) <= start_ms:
            continue
        text = scene.ocr_text.strip()
        if text.startswith('<OCR failed:'):
            continue
        lines.extend(line.strip() for line in text.splitlines() if line.strip())
    return list(dict.fromkeys(lines))


def export_episode(root, number, video, analysis, client, log, should_stop, *, title="", previous=None, render=True):
    saved = root/f'episode-{number:04d}.json'
    if previous is None and saved.is_file():
        try: previous=json.loads(saved.read_text(encoding='utf-8'))
        except (OSError,ValueError): previous=None
    with video.open("rb") as source:
        fingerprint = hashlib.file_digest(source, "sha256").hexdigest()
    folder = f"episode-{number:04d}"
    duration = analysis.duration
    shots = []
    spans = scene_spans(analysis)
    # Existing shot boundaries identify saved prompts and asset bindings.
    if previous and previous.get('sourceFingerprint') == fingerprint and previous.get('layoutVersion') == 2:
        saved_spans = [(shot['startMs'], shot['endMs']) for shot in previous.get('shots', [])]
        detected_spans = [(round(start * 1000), round(end * 1000)) for start, end in spans]
        if (saved_spans and saved_spans != detected_spans
                and saved_spans[0][0] == 0 and saved_spans[-1][1] == round(duration * 1000)
                and all(start < end for start, end in saved_spans)
                and all(a[1] == b[0] for a, b in zip(saved_spans, saved_spans[1:]))):
            spans = [(start / 1000, end / 1000) for start, end in saved_spans]
    layout = hashlib.sha256(json.dumps(spans).encode()).hexdigest()[:12]
    for index, (start, end) in enumerate(spans, start=1):
        anchor = (start + end) / 2
        percent = round(anchor / duration * 100, 2)
        if should_stop():
            return None
        cache = root / "cache" / folder / fingerprint[:20] / layout / f"shot-{index}"
        cache.mkdir(parents=True, exist_ok=True)

        frames = {"preview": anchor, "reference-start": start,
                  "reference-action-a": start + (end - start) / 3,
                  "reference-action-b": start + (end - start) * 2 / 3,
                  "reference-end": max(start, end - min(.15, (end-start)/4))}
        missing = [(cache/f'{name}.jpg', min(at, max(0, duration-.25)))
                   for name,at in frames.items() if not (cache/f'{name}.jpg').is_file()]
        def extract_missing(item):
            if should_stop(): return
            path,at = item
            extract_frame(video, path, at)
        # Two bounded decoders amortize per-frame FFmpeg startup/seek latency.
        # Avoid unconstrained per-shot pools on large dramas or Windows laptops.
        if missing:
            with ThreadPoolExecutor(max_workers=2) as frame_pool:
                list(frame_pool.map(extract_missing, missing))
        screen_text = screen_text_for_span(analysis.scenes, round(start * 1000), round(end * 1000))
        transcript = " ".join(
            segment.text for segment in analysis.transcript if segment.start < end and segment.end > start
        )
        details = {key: "" for key in FIELDS}
        details["segment_title"] = f"第{number}集 · 镜头 {index:02d}"
        details["dialogue"] = transcript or ' '.join(screen_text)
        shots.append({
            "index": index, "anchorPercent": percent, "anchorMs": round(anchor * 1000),
            "startMs": round(start * 1000), "endMs": round(end * 1000),
            "previewPath": (cache / "preview.jpg").relative_to(root).as_posix(),
            "referencePaths": [(cache / f"{name}.jpg").relative_to(root).as_posix()
                               for name in frames if name != "preview"],
            "analysis": details, "screenText": screen_text, "metrics": {},
        })

    if previous and previous.get("sourceFingerprint") == fingerprint and previous.get("layoutVersion") == 2:
        old_shots = {s["index"]: s for s in previous["shots"]}
        for shot in shots:
            old = old_shots.get(shot["index"], {})
            if (old.get("analysis") and old.get("startMs") == shot["startMs"]
                    and old.get("endMs") == shot["endMs"]):
                shot["analysis"] = old["analysis"]
                shot["analysisStatus"] = old.get("analysisStatus", "unavailable")
                for field in ("analysisRoute", "analysisAttempts", "promptEdited", "promptUpdatedAt", "analysisError"):
                    if field in old:
                        shot[field] = old[field]

    # Save successful shots immediately so stopping a long episode does not lose them.
    from ..project_store import write_json
    checkpoint_lock=threading.RLock()
    snapshot=dict(layoutVersion=2,episode=number,workTitle=title,sourcePath=video.name,
        sourceFile=str(video.resolve()),sourceFingerprint=fingerprint,durationMs=round(duration*1000),
        segmentTitle=shots[0]['analysis']['segment_title'],shots=shots)
    def checkpoint():
        with checkpoint_lock:
            write_json(saved,snapshot)
            complete=sum(s.get('analysisStatus')=='complete' for s in shots)
            failed=sum(s.get('analysisStatus')=='failed' for s in shots)
            log('delivery',f'第{number}集视觉进度：已完成 {complete+failed}/{len(shots)}，成功 {complete}，失败 {failed}；结果已保存')
    if client is not None:
        with _VISION_LOCK:
            state=vars(client).get('_delivery_vision_state')
            if not isinstance(state,dict):
                state=dict(lock=threading.Lock(),failures=0,reason='')
                client._delivery_vision_state=state
    if client is not None and not should_stop():
        def enrich(shot):
            if shot.get("analysisStatus") == "complete":
                return
            if should_stop():
                return
            with state['lock']:
                reason=state['reason'] if state['failures']>=3 else ''
            if reason:
                with checkpoint_lock:
                    shot.update(analysisStatus='failed',analysisAttempts=0,analysisError='本次视觉服务连续失败，未继续重复请求：'+reason)
                    checkpoint()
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
                    with checkpoint_lock:shot["analysisRoute"] = dict(route)
                result = analyze_shot(client, prompt, frames, log, should_stop,
                                      f'{video.name} 镜头 {shot["index"]}')
                if result is None:
                    return
                enriched, attempts = result
                with checkpoint_lock:
                    shot['analysisAttempts']=attempts
                    for key in details.keys() - {"dialogue", "ambient_sound", "music"}:
                        if isinstance(enriched.get(key), str) and enriched[key].strip():
                            details[key] = enriched[key].strip()
                    shot["analysisStatus"] = "complete"
                    checkpoint()
                with state['lock']:state['failures']=0
            except Exception as exc:
                with checkpoint_lock:
                    shot["analysisStatus"] = "failed"
                    shot["analysisError"] = str(exc)[:1000]
                    shot["analysisAttempts"] = getattr(exc, "attempts", 1)
                    checkpoint()
                with state['lock']:
                    state['failures']+=1;state['reason']=str(exc)[:600]
                    if state['failures']==3:log('delivery','视觉服务连续3个镜头未完成，暂停本作品后续视觉请求；已保存的分镜和其他交付继续，可稍后修复')
                log("delivery", f'{video.name} 镜头 {shot["index"]}：视觉分析失败 — {exc}')

        checkpoint()
        concurrency = int(ai_config.settings().get("vision_concurrency", 3))
        with ThreadPoolExecutor(max_workers=max(1, min(concurrency, len(shots)))) as pool:
            list(pool.map(enrich, shots))
    else:
        for shot in shots:
            shot.setdefault("analysisStatus", "unavailable")

    if should_stop():
        return None
    episode = {
        "layoutVersion": 2, "episode": number, "workTitle": title, "sourcePath": video.name, "sourceFile": str(video.resolve()), "sourceFingerprint": fingerprint,
        "durationMs": round(duration * 1000), "segmentTitle": shots[0]["analysis"]["segment_title"],
        "shots": shots,
    }
    from ..project_store import apply_edits
    output_root = root.parent.parent if root.name == 'demo-project' else root.parent
    episode['projectRootRelative'] = '../..' if root.name == 'demo-project' else '..'
    apply_edits(episode, output_root)
    if not render:
        page = root / 'render' / folder / 'page.html'
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(_episode_html(episode), encoding='utf-8')
        return episode
    page = root / "render" / folder / "page.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    overview_shots = []
    for shot in episode['shots'][:12]:
        # PNG is an overview; keep the full text in JSON/HTML and cap only the
        # print copy to avoid hundreds of thousands of screenshot pixels high.
        overview_shots.append(dict(shot, analysis={key: (str(value)[:220]+'…（完整内容见网页）' if len(str(value))>220 else value)
                                                   for key,value in shot['analysis'].items()}))
    print_episode = dict(episode, shots=overview_shots, totalShotCount=len(episode["shots"]))
    if len(episode["shots"]) > 12:
        log("delivery", f"第{number}集共 {len(episode['shots'])} 个镜头，网页和工作台保存全部，PNG 展示前12个")
    page.write_text(_episode_html(print_episode), encoding="utf-8")
    png = page.with_name("master.png")
    rendered = False
    try:
        if str(root.resolve()) in _BROWSER_FAILURES:
            raise RuntimeError('本作品先前截图失败，直接采用本地渲染：'+_BROWSER_FAILURES[str(root.resolve())])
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
        # Assets live beside the engineering directory, not inside it. Keep the
        # same relative layout over HTTP as on disk (including Chinese names).
        with serve_directory(output_root) as base:
            rendered = capture_png(base + "/" + quote(page.relative_to(output_root).as_posix()), png,
                                   should_stop, ready=ready, full_page=True)
        episode["renderBackend"] = "browser"
    except Exception as exc:
        first_failure = str(root.resolve()) not in _BROWSER_FAILURES
        if first_failure:
            _BROWSER_FAILURES[str(root.resolve())] = str(exc)[-1200:]
            log("delivery", f"{video.name}：浏览器渲染失败 — {type(exc).__name__}：{exc}；已改用本地渲染，本作品后续集数跳过浏览器重试")
        else:
            log("delivery", f"{video.name}：沿用本地工程图渲染，避免重复等待浏览器超时")
        from .workbench_render import render_episode_png
        rendered = render_episode_png(print_episode, root, png, should_stop)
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
    page.write_text(_episode_html(episode), encoding="utf-8")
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
        assets_html = ''
        for asset in shot.get('assetReferences', []):
            path = asset.get('imagePath', '')
            state = {'complete':'已生成并核对', 'uploaded':'上传参考', 'pending':'原片参考', 'failed':'生成未完成', 'missing':'已缺失'}.get(asset.get('status'), '参考')
            image = (f'<img src="../../{quote(episode.get("projectRootRelative", "..")+"/"+path)}" alt="资产参考">' if path else '')
            assets_html += f'<figure>{image}<figcaption>{html.escape(asset["name"])} · {state}</figcaption></figure>'
        cards.append(f'''<article data-shot="{shot['index']}">
<section><img class="preview" src="../../{preview}" alt="镜头预览"><h3>四宫格参考</h3><div class="grid">{grid}</div></section>
<section><h2>{html.escape(details["segment_title"])}</h2>
<p>{shot["startMs"] / 1000:.2f}–{shot["endMs"] / 1000:.2f} 秒 · {shot["anchorPercent"]}% 取样</p><dl>{rows}</dl></section>
<aside><h3>剧情描述</h3><p>{html.escape(details["novel_text"] or '—')}</p>
<h3>角色资产</h3><p>{html.escape(details["character_asset"] or '—')}</p><h3>镜头绑定资产</h3><div class="grid">{assets_html or '未绑定资产'}</div></aside></article>''')
    overview_note = (f'<p>PNG 概览展示前12个镜头，共 {episode["totalShotCount"]} 个；完整分镜请查看网页或制作工作台。</p>'
                     if episode.get('totalShotCount', 0) > 12 else '')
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
<main id="storyboard-view" class="view-panel">{overview_note}{''.join(cards)}</main>{extra_panels(episode)}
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

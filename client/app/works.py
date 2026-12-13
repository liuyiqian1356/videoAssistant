"""Work-level processing behind the "single work" and "batch" pages: one
*work* is a folder of videos (e.g. one drama's episodes). For each work we
analyze every video (scene detect + OCR + optional Whisper transcript) and
produce the deliverables the user ticked.

No tkinter in here -- progress goes out through the `log(channel, message)`
callback, where channel is "main" (per-video progress) or "delivery"
(deliverable results), so a UI can route them to separate log panes.
"""
from __future__ import annotations

import dataclasses
import datetime
import json
import hashlib
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import nullcontext
from pathlib import Path
from typing import Callable

from .ai_storyboard.generator import generate_storyboard
from .ai_storyboard.work_title import generate_work_identity
from .ai_storyboard.providers import ProviderError
from .cost_report import service as cost_service
from .cost_report.word_export import export_docx as export_cost_docx
from .cost_report.delivery import export_cost_png
from .dedup.scanner import scan as scan_duplicates
from .dedup.processor import (DEEP as MODE_DEEP_DEDUP, NORMAL as MODE_NORMAL,
                              SMART as MODE_SMART_DEDUP, PRESETS, VIDEO_MODES,
                              ProcessingCancelled, VideoSettings, probe, process_video)
from .media_tools import executable
from .video_slicer import DEFAULT_SLICE_SECONDS, slice_video, plan_segments
from .video_merge import prepare_episode_groups, prepare_full_series
from .video_requirements import episode_stem,normalized_title,rename_episode,audit_outputs,journal_final_rows
from .storyboard import package_assets, workbench
from .storyboard.ffmpeg_tools import cut_clip, probe_duration_seconds
from .storyboard.export import export_docx as export_analysis_docx
from .storyboard.pipeline import analyze_video
from .storyboard.models import VideoAnalysis
from .delivery_repair import Journal, save_analysis, load_analysis, record_episode

MIN_CLIP_SECONDS = 0.5  # shorter "scenes" are detector flicker, not usable clips

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm"}

MODE_SCENES_OCR = "场景 + 画面文字"
MODE_WITH_TRANSCRIPT = "场景 + 画面文字 + 字幕转写"
MODE_DUPLICATE_SCAN = "相似视频扫描"
TASK_ANALYSIS = "内容分析"
TASK_VIDEO = "视频输出"
TASK_SCAN = "相似度检测"
# New tasks select video delivery or similarity detection. Analysis-only modes
# remain readable/executable for existing task history and delivery journals.
TASK_TYPES = (TASK_VIDEO, TASK_SCAN)
TASK_MODES = {
    TASK_ANALYSIS: [MODE_WITH_TRANSCRIPT, MODE_SCENES_OCR],
    TASK_VIDEO: [MODE_NORMAL, MODE_SMART_DEDUP, MODE_DEEP_DEDUP],
    TASK_SCAN: [MODE_DUPLICATE_SCAN],
}
MODES = [mode for modes in TASK_MODES.values() for mode in modes]

WHISPER_MODELS = ["tiny", "base", "small", "medium"]

LogFn = Callable[[str, str], None]

# Per-episode storyboard/engineering artwork is intentionally capped so long
# series do not produce an unwieldy delivery directory.
MAX_DELIVERY_ART_EPISODES = 8
ProgressFn = Callable[[str, int | None], None]


@dataclasses.dataclass
class WorkRequest:
    input_dir: Path
    output_dir: Path
    title: str
    mode: str = MODE_WITH_TRANSCRIPT
    whisper_model: str = "small"
    deliver_report: bool = True
    deliver_cost: bool = False
    deliver_storyboard: bool = True
    deliver_clips: bool = False
    deliver_poster: bool = False
    deliver_engineering: bool = True
    cost_template_path: Path | None = None
    video_settings: VideoSettings | None = None
    deliver_editor_capture: bool = False
    generated_synopsis: str = ""
    merge_episodes: int = 1
    deliver_demo_video: bool = False
    deliver_workbench: bool = False
    deliver_assets: bool = False
    deliver_proof: bool = False
    deliver_rails: bool = False
    rail_transcript: bool = False
    report_profile: dict | None = None


def list_videos(folder: Path) -> list[Path]:
    try:
        return sorted(
            (p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS),
            key=lambda p: tuple(int(part) if i % 2 else part.casefold()
                                for i, part in enumerate(re.split(r"(\d+)", p.name))),
        )
    except OSError:
        return []


def find_works(root: Path) -> list[Path]:
    """Batch discovery: every direct subfolder holding videos is a work
    (the root itself too, if it has videos directly inside)."""
    root = Path(root)
    works = [root] if list_videos(root) else []
    try:
        subs = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        subs = []
    works.extend(p for p in subs if list_videos(p))
    return works


def _safe_name(name: str) -> str:
    return "".join("_" if c in '\\/:*?"<>|' else c for c in name).strip() or "未命名作品"


def identity_journal_path(req):
    fingerprint = hashlib.sha256(str(req.input_dir.resolve()).encode()).hexdigest()[:16]
    return Path(req.output_dir) / (".pending-" + fingerprint) / ".delivery-state.json"


def run_work(req: WorkRequest, log: LogFn, should_stop: Callable[[], bool] = lambda: False,
             *, progress: ProgressFn = lambda _stage, _percent: None, on_journal=lambda _path: None, resume=False) -> tuple[int, int]:
    """Returns (videos_ok, videos_failed). Never raises for per-video or
    per-deliverable failures -- they're logged and counted instead, so one
    bad episode doesn't abort the whole work."""
    if req.deliver_cost and req.report_profile is None:
        req=dataclasses.replace(req,report_profile=_report_snapshot())
    videos = list_videos(req.input_dir)
    if (not isinstance(req.merge_episodes, int) or isinstance(req.merge_episodes, bool)
            or req.merge_episodes < 1 or req.merge_episodes > 99):
        log("main", "合并集数设置无效，请选择 1～99 集。")
        return 0, len(videos)
    if req.mode in VIDEO_MODES and videos and not req.generated_synopsis:
        progress("正在分析内容并生成新剧名", None)
        log("main", f"《{req.title}》：开始根据内容生成新剧名和简介")
        try:
            identity = generate_work_identity(req.input_dir, req.title, videos, should_stop, log)
        except Exception as exc:
            if should_stop():
                return 0, 0
            pending = identity_journal_path(req)
            identity_journal = Journal(pending, req)
            identity_journal.record("identity", "identity", "剧名与简介生成", error=str(exc))
            on_journal(pending)
            log("main", f"生成新剧名失败 — {exc}")
            if req.deliver_storyboard:
                log("delivery", f"AI 分镜脚本未执行：作品预处理失败 — {exc}。"
                    "若提示模型未配置或不可用，请检查 AI 服务配置中的文字模型及后台内置模型状态。")
            return 0, len(videos)
        if identity is None or should_stop():
            return 0, 0
        title, synopsis = identity
        req = dataclasses.replace(req, title=title, generated_synopsis=synopsis)
        log("main", f"新剧名：《{req.title}》")
    if req.mode in VIDEO_MODES:
        normalized=normalized_title(req.title)
        if normalized!=req.title:
            log("delivery",f"剧名规范化：{req.title} → {normalized}；提审时请填写规范后的剧名")
            req=dataclasses.replace(req,title=normalized)
    out_dir = Path(req.output_dir) / _safe_name(req.title)
    if req.mode in VIDEO_MODES and out_dir.resolve() == req.input_dir.resolve():
        log("main", "输出作品目录与输入目录相同，请另选输出目录，避免覆盖源视频。")
        return 0, len(videos)
    out_dir.mkdir(parents=True, exist_ok=True)
    journal_path = out_dir / ".delivery-state.json"
    journal = Journal(journal_path, resume=True) if resume and journal_path.is_file() else Journal(journal_path, req, resume=resume)
    pending = identity_journal_path(req)
    if pending.is_file() and pending != journal.path:
        old = Journal(pending)
        old.data["redirect"] = str(journal.path.resolve())
        old.save()
    on_journal(journal.path)
    log("main", f"开始处理《{req.title}》：{len(videos)} 个视频 → {out_dir}")

    if videos:
        try:
            executable("ffmpeg")
            executable("ffprobe")
        except FileNotFoundError as exc:
            log("main", f"错误：{exc}")
            return 0, len(videos)

    settings = req.video_settings or PRESETS.get(req.mode, PRESETS[MODE_SMART_DEDUP])
    if req.mode in VIDEO_MODES and settings.merge_full_series and len(videos) > 1:
        try:
            videos = prepare_full_series(videos, out_dir, journal, log, should_stop, progress)
        except ProcessingCancelled:
            log("main", "已停止；整剧合并母片保留供继续处理")
            return 0, 0
        except Exception as exc:
            log("main", f"整剧合并失败：{exc}")
            return 0, len(videos)
    elif req.mode in VIDEO_MODES and req.merge_episodes > 1:
        try:
            videos = prepare_episode_groups(videos, out_dir, req.merge_episodes, journal, log,
                                            should_stop, progress)
        except ProcessingCancelled:
            log("main", "已停止；已合并的临时集会保留供继续使用")
            return 0, 0
        except Exception:
            log("main", "集数组合未完成，修复合并步骤后会继续后续处理")
            return 0, len(videos)

    if req.mode in VIDEO_MODES:
        if videos and settings.merge_full_series:
            delivery_videos = []
            log("delivery", "整剧交付内容将在分段完成后，按新的集数分别生成。")
            ok, failed = _run_video_output(req, videos, out_dir, log, should_stop, progress,
                                           journal=journal, delivery_videos=delivery_videos)
            if delivery_videos and not should_stop():
                log("delivery", f"按分段后的 {len(delivery_videos)} 集生成交付内容")
                for number, video in enumerate(delivery_videos, 1):
                    if should_stop():
                        break
                    _deliver_video_assets(req, video, video.stem, number, len(delivery_videos),
                                          out_dir, log, should_stop, progress, journal)
                _run_deliverables(req, delivery_videos, out_dir, log, should_stop,
                                  progress, journal=journal)
        elif videos and settings.smart_retime:
            retimed=[]
            log('delivery','智能重切已启用：报告、分镜与分轨图将在成片完成后，使用重切后的实际时间轴。')
            ok,failed=_run_video_output(req,videos,out_dir,log,should_stop,progress,journal=journal,delivery_videos=retimed)
            if retimed and not should_stop():
                _run_deliverables(req,[p for _,p in retimed],out_dir,log,should_stop,progress,
                                  journal=journal,episode_numbers=[n for n,_ in retimed])
        elif videos:
            log("delivery", "视频输出与交付内容并行处理，内容分析使用原始视频。")
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="work-delivery") as pool:
                delivery = pool.submit(_run_deliverables, req, videos, out_dir, log, should_stop, progress, journal=journal, defer_proof=True)
                ok, failed = _run_video_output(req, videos, out_dir, log, should_stop, progress, journal=journal)
                if not delivery.done() and not should_stop():
                    progress("成片处理结束，正在完成交付内容", None)
                try:
                    delivery.result()
                except Exception as exc:
                    log("delivery", f"交付任务失败 — {exc}")
            _export_proof(req,out_dir,journal,log,should_stop,progress)
        else:
            ok = failed = 0
        log("main", f"《{req.title}》处理结束：视频输出成功 {ok}，失败 {failed}")
        return ok, failed

    if req.mode == MODE_DUPLICATE_SCAN:
        progress("正在扫描视频相似度", None)
        log("main", "相似视频扫描：每个视频抽取 9 帧判断画面相似；匹配项再用 SHA-256 核实文件是否完全相同")
        try:
            report = scan_duplicates(req.input_dir, samples=9, max_distance=8)
            path = out_dir / f"{_safe_name(req.title)}_去重报告.json"
            path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except Exception as exc:
            log("main", f"相似视频扫描失败 — {exc}")
            return 0, len(videos)
        for match in report["matches"]:
            first, second = Path(match["first"]).name, Path(match["second"]).name
            if match["identical_file"]:
                log("main", f"文件完全相同：{first} ↔ {second}（SHA-256 一致）")
            else:
                log("main", f"画面相似：{first} ↔ {second}（平均距离 {match['mean_phash_distance']}/64；文件内容不完全相同）")
        for error in report["errors"]:
            log("main", f"跳过 {Path(error['path']).name}：{error['error']}")
        log("delivery", f"相似度报告已生成：{path}（文件完全相同 {report['exact_duplicate_pairs']} 对，画面相似 {report['visually_similar_pairs']} 对）")
        return report["scanned"], len(report["errors"])

    ok, failed = _run_deliverables(req, videos, out_dir, log, should_stop, progress, journal=journal)
    log("main", f"《{req.title}》处理结束：成功 {ok}，失败 {failed}")
    return ok, failed


def _run_video_output(req, videos, out_dir, log, should_stop, progress, *, journal=None, episode_numbers=None, delivery_videos=None):
    journal = journal or Journal(out_dir / ".delivery-state.json", req)
    settings = req.video_settings or PRESETS[req.mode]
    ok = failed = 0
    full_series = settings.merge_full_series
    if req.deliver_editor_capture and len(videos) > MAX_DELIVERY_ART_EPISODES:
        log("delivery", f"剪辑器工程图最多生成前 {MAX_DELIVERY_ART_EPISODES} 集，后续集数跳过工程图截图")
    for index, video in zip(episode_numbers or range(1,len(videos)+1), videos):
        if should_stop():
            log("main", "已停止")
            break
        stage = f"第 {index}/{len(videos)} 集 · {req.mode}"
        progress(stage, 0)
        log("main", f"[{index}/{len(videos)}] {video.name}：开始{req.mode}")
        try:
            stem = f"{_safe_name(req.title)}-全剧" if full_series else episode_stem(req.title,index)
            episode_settings = settings
            episode_mode = req.mode
            override = journal.data.get('episode_overrides', {}).get(str(index)) if not full_series else None
            if override:
                episode_settings = VideoSettings(**override['settings'])
                episode_settings.validate()
                episode_mode = override['mode']
                if episode_mode not in VIDEO_MODES:raise ValueError('逐集处理模式无效')
            key = f"video:{index}"
            reused = journal.reusable(key)
            if reused:
                path = Path(journal.data['steps'][key]['target'])
                if not full_series:path=rename_episode(path,req.title,index,journal)
                log('main', f'{video.name}：复用已校验的成片，继续未完成交付')
            else:
                path = process_video(video, out_dir, episode_mode, episode_settings, should_stop, filename=f"{stem}.mp4",
                                 on_progress=lambda percent: progress(stage, percent),
                                 on_log=lambda message: log("main", f"{video.name}：{message}"))
        except ProcessingCancelled:
            log("main", "已停止；未完成的临时视频已清理")
            break
        except Exception as exc:
            failed += 1
            journal.record(f"video:{index}", "video", f"第{index}集视频输出", number=index, video=video, error=str(exc))
            log("main", f"[{index}/{len(videos)}] {video.name}：失败 — {exc}")
            continue
        ok += 1
        if not reused:
            journal.record(f"video:{index}", "video", f"第{index}集视频输出", number=index, video=video, target=path, outputs=[path])
        log("delivery", f"视频已生成并校验：{path}")
        if full_series:
            try:
                segment_seconds = settings.long_video_segment_minutes * 60
                full_duration = probe(path)["duration"]
                minimum_tail = (settings.long_video_min_tail_minutes or 2)*60
                ranges = plan_segments(full_duration, segment_seconds, minimum_tail)
                if len(ranges) <= 1:
                    log("delivery", f"整剧时长 {full_duration / 60:.1f} 分钟，按末集最低 {minimum_tail/60:g} 分钟规则保留为一个视频，无需分段")
                    path=rename_episode(path,req.title,1,journal)
                    journal.record("video:full-series-segments", "video", "整剧固定时长分段",
                                   video=path, pieces=[path], skipped=True, outputs=[path], reason="时长不足分段或短尾并入后仅一段")
                    pieces = [path]
                else:
                    old_segments = journal.data['steps'].get('video:full-series-segments', {})
                    expected = {a['path']: a['sha256'] for a in old_segments.get('artifacts', [])} or None
                    from .episode_rerun import segment_overrides_needing_restore, restore_segment_overrides
                    restore_overrides = segment_overrides_needing_restore(journal, old_segments, should_stop) if journal.resume else []
                    pieces = ([Path(p) for p in old_segments['pieces']] if journal.reusable('video:full-series-segments') else
                        slice_video(path, out_dir / "长剧分段", segment_seconds,
                                         prefix=_safe_name(req.title), category="分段", should_stop=should_stop,
                                         encoder_mode=settings.encoder_mode, on_log=lambda message:log("main",message),
                                         min_tail_seconds=minimum_tail, reuse_existing=journal.resume, expected_hashes=expected,episode_title=req.title))
                    pieces=[rename_episode(p,req.title,n,journal) for n,p in enumerate(pieces,1)]
                    failed += restore_segment_overrides(journal, pieces, restore_overrides, log, should_stop, progress)
                    merged_tail = ranges[-1][1] > segment_seconds + .001
                    tail_note = f"；短尾已并入前集，末集 {ranges[-1][1]/60:.2f} 分钟（允许超过单段时长）" if merged_tail else ""
                    log("delivery", f"整剧已按每段 {settings.long_video_segment_minutes} 分钟切成 {len(pieces)} 段{tail_note}")
                    journal.record("video:full-series-segments", "video", "整剧固定时长分段", video=path, pieces=pieces, outputs=pieces)
                if delivery_videos is not None:
                    delivery_videos.extend(pieces)
            except Exception as exc:
                failed += 1
                journal.record("video:full-series-segments", "video", "整剧固定时长分段", video=path, error=str(exc))
                log("delivery", f"整剧分段失败 — {exc}")
            continue
        if delivery_videos is not None:delivery_videos.append((index,path))
        _deliver_video_assets(req, path, stem, index, len(videos), out_dir, log,
                              should_stop, progress, journal)
    if not should_stop():
        try:
            audit_outputs(out_dir,req.title,journal_final_rows(journal),log,should_stop)
        except Exception as error:
            if not should_stop():log('delivery',f'成片提审检查未完成 — {type(error).__name__}：{error}；成片已保留')
    return ok, failed


def _deliver_video_assets(req, path, stem, index, total, out_dir, log, should_stop, progress, journal):
    editor_capture = req.deliver_editor_capture and index <= MAX_DELIVERY_ART_EPISODES
    if editor_capture and journal.reusable(f"editor:{index}"):
        editor_capture = False
        log('delivery', f'{stem}：剪辑器截图已完成，继续其他交付')
    if (req.deliver_clips or editor_capture) and not should_stop():
        if editor_capture and not journal.reusable(f"editor:{index}"):
            journal.record(f"editor:{index}", "editor", f"第{index}集剪辑器截图", number=index, video=path, error="等待切片和剪辑器截图")
        workspace = (nullcontext(out_dir / "素材") if req.deliver_clips
                     else tempfile.TemporaryDirectory(prefix="editor-clips-"))
        try:
            with workspace as clips_root:
                progress(f"第 {index}/{total} 集 · 生成固定时长素材", None)
                expected_slices = {a['path']:a['sha256'] for a in journal.data['steps'].get(f"slices:{index}",{}).get('artifacts',[])} or None
                pieces = journal.call(f"slices:{index}", "slices", f"第{index}集固定时长素材",
                    lambda: slice_video(path, Path(clips_root), DEFAULT_SLICE_SECONDS, prefix=stem, category="素材", should_stop=should_stop,
                        reuse_existing=journal.resume,
                        expected_hashes=expected_slices,
                        encoder_mode=(req.video_settings or PRESETS[req.mode]).encoder_mode,
                        on_log=lambda message:log("main",f"{stem}：{message}")),
                    number=index, video=path)
                journal.record(f"slices:{index}", "slices", f"第{index}集固定时长素材", number=index, video=path, pieces=pieces, outputs=pieces, result=Journal._pack_result(pieces))
                log("delivery", f"{stem}：已按 {DEFAULT_SLICE_SECONDS} 秒切出 {len(pieces)} 段素材")
                if editor_capture and not should_stop():
                    from .fablecut_capture import capture_episode

                    target = out_dir / "工程图输出" / f"{stem}.png"
                    progress(f"第 {index}/{total} 集 · 生成剪辑器截图", None)
                    if journal.call(f"editor:{index}", "editor", f"第{index}集剪辑器截图",
                        lambda: capture_episode(pieces, target, f"{req.title} · 第{index}集", should_stop),
                        number=index, video=path, pieces=pieces, outputs=[target]):
                        log("delivery", f"剪辑器截图已生成：{target}")
        except ProcessingCancelled:
            log("delivery", f"{stem}：素材生成已停止")
            return
        except Exception as exc:
            log("delivery", f"{stem}：素材或剪辑器截图失败 — {exc}")


def _report_snapshot():
    from .report_settings import snapshot
    try:return snapshot()
    except Exception as error:return {'_error':'报审默认资料不可用：'+str(error)}


def _export_proof(req,out,journal,log,stop,progress):
    if not req.deliver_proof or stop():return
    from .proof_package import build_proof
    try:journal.call('proof-package','proof-package','结构化证明包',lambda:build_proof(out,req.title,stop,log,progress),reuse=False)
    except Exception as error:
        if not stop():log('delivery',f'结构化证明包生成失败 — {type(error).__name__}：{error}；其他交付保留')


def _run_deliverables(req, videos, out_dir, log, should_stop,
                      progress=lambda _stage, _percent: None, *, journal=None, defer_proof=False,episode_numbers=None):
    if req.deliver_cost and req.report_profile is None:
        req=dataclasses.replace(req,report_profile=_report_snapshot())
    # Analysis/engineering remain ordered; independent HTTP tasks have separate
    # bounded workers so a poster/script failure or retry never stalls analysis.
    futures = []
    class Background:
        def submit(self, action):
            future = pool.submit(action)
            futures.append(future)
            return future
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix='delivery-independent') as pool:
        result = _run_deliverables_impl(req, videos, out_dir, log, should_stop, progress,
                                       journal=journal, background=Background(),episode_numbers=episode_numbers)
        pending = set(futures)
        while pending:
            done, pending = wait(pending, timeout=15)
            for future in done:
                try: future.result()
                except Exception as exc:
                    log('delivery', f'独立交付子任务失败 — {type(exc).__name__}：{exc}；其他交付继续')
            if pending:
                log('delivery', f'其他交付已推进，仍有 {len(pending)} 项独立交付正在完成或重试')
    if not defer_proof:
        _export_proof(req,out_dir,journal or Journal(out_dir/".delivery-state.json"),log,should_stop,progress)
    return result


def _run_deliverables_impl(req, videos, out_dir, log, should_stop,
                      progress=lambda _stage, _percent: None, *, journal=None, background=None,episode_numbers=None):
    journal = journal or Journal(out_dir / ".delivery-state.json", req)
    video_mode = req.mode in VIDEO_MODES
    if video_mode:
        original_log = log
        log = lambda _channel, message: original_log("delivery", message)

    progress("正在准备交付内容", None)
    synopsis = ""
    episode_count = str(max(episode_numbers) if episode_numbers else len(videos))
    if (video_mode or req.deliver_poster) and not should_stop():
        try:
            synopsis, episode_count = journal.call("metadata", "metadata", "作品资料", lambda: package_assets.export_metadata(
                req.input_dir, out_dir, req.title, videos, synopsis=req.generated_synopsis,
                episode_count=int(episode_count) if episode_numbers or (video_mode and (req.merge_episodes > 1 or
                    (req.video_settings and req.video_settings.merge_full_series))) else None), outputs=[out_dir/"简介.txt",out_dir/"集数.txt"])
            log("delivery", "作品资料已整理：简介.txt、集数.txt")
        except Exception as exc:
            journal.record("metadata", "metadata", "作品资料", error=str(exc))
            log("delivery", f"作品资料整理失败 — {exc}")

    def independent_artifacts():
        if req.deliver_poster and videos and not should_stop():
            try:
                journal.call("poster", "poster", "AI 海报", lambda: package_assets.export_poster(req.input_dir, out_dir, req.title, synopsis, videos[0], log, should_stop,
                                             reuse_source=not bool(req.generated_synopsis), videos=videos, require_ai=True, force=journal.resume), outputs=[out_dir/"海报.jpg"])
            except Exception as exc:
                if should_stop():
                    return
                journal.record("poster", "poster", "AI 海报", error=str(exc))
                log("delivery", f"海报生成失败 — {exc}")

        if req.deliver_cost and video_mode and not should_stop():
            try:
                duration = None
                if episode_count.strip() == str(len(videos)):
                    duration = sum(probe_duration_seconds(video) for video in videos)
                path = journal.call("cost", "cost", "成本配置报告", lambda: export_cost_png(req.input_dir, out_dir, req.title, episode_count, duration,
                                       req.cost_template_path, should_stop, reuse_source=not bool(req.generated_synopsis), report_profile=req.report_profile))
                if path:
                    log("delivery", f"成本配置 PNG 已交付：{path.name}")
            except Exception as exc:
                journal.record("cost", "cost", "成本配置报告", error=str(exc))
                log("delivery", f"成本配置比例情况报告生成失败 — {exc}")
    background.submit(independent_artifacts)

    def script_task():
        if req.deliver_storyboard and not should_stop():
            try:
                journal.call("storyboard", "storyboard", "AI 分镜脚本", lambda: _deliver_ai_storyboard(req, out_dir, log, strict=True, should_stop=should_stop))
            except Exception as exc:
                log("delivery", f"AI 分镜脚本生成失败 — {type(exc).__name__}：{exc}；其他交付继续")
    script_future = background.submit(script_task)

    client = None
    need_engineering = req.deliver_engineering or req.deliver_assets or req.deliver_proof
    if need_engineering and not should_stop() and any(not journal.reusable(f"engineering:{i}") for i in range(1,min(len(videos),MAX_DELIVERY_ART_EPISODES)+1)):
        log("delivery", f"AI 分镜工程图任务已启用：{out_dir / 'AI分镜工程图'}")
        from .ai_storyboard.routing import vision_client, route_label
        try:
            client = vision_client()
            log("delivery", f"分镜视觉调用：{route_label(client)}")
        except Exception as exc:
            log("delivery", f"视觉模型不可用，工程图仅包含关键帧和识别文字 — {exc}")

    episodes = []
    engineering_dir = out_dir / "AI分镜工程图"
    ok = failed = 0
    if req.deliver_report or req.deliver_rails or (not video_mode and req.deliver_clips):
        analysis_videos = videos
    elif need_engineering:
        analysis_videos = videos[:MAX_DELIVERY_ART_EPISODES]
    elif not video_mode:
        analysis_videos = videos
    else:
        analysis_videos = []
    if need_engineering and len(videos) > MAX_DELIVERY_ART_EPISODES:
        log("delivery", f"AI 分镜工程图最多生成前 {MAX_DELIVERY_ART_EPISODES} 集，后续集数跳过")
    with tempfile.TemporaryDirectory(prefix="work-analysis-") as temporary:
        source_numbers={str(v):n for n,v in zip(episode_numbers or range(1,len(videos)+1),videos)}
        for position, video in enumerate(analysis_videos, start=1):
            i=source_numbers[str(video)]
            if should_stop():
                log("main", "已停止")
                break
            stage = f"第 {i}/{len(analysis_videos)} 集"
            progress(f"{stage} · 开始分析", None)
            log("main", f"[{i}/{len(analysis_videos)}] {video.name}：开始分析")

            def analysis_progress(message):
                progress(f"{stage} · {message}", None)
                log("main", f"{video.name}：{message}")
            analysis_ok = True
            try:
                cache = out_dir / ".delivery-cache" / f"analysis-{i:04d}.json"
                analysis = load_analysis(cache) if journal.reusable(f"analysis:{i}") else None
                if analysis is not None and any(s.frame_path and not Path(s.frame_path).is_file() for s in analysis.scenes):
                    analysis = None
                if analysis is None:
                    analysis = analyze_video(
                        video,
                        out_dir / ".delivery-cache" / f"frames-{i:04d}",
                        whisper_model_size=req.whisper_model,
                        include_transcript=(req.mode == MODE_WITH_TRANSCRIPT),
                        on_progress=analysis_progress,
                    )
            except Exception as e:  # one bad video must not abort the work
                failed += 1
                journal.record(f"analysis:{i}", "analysis", f"第{i}集内容分析", number=i, video=video, error=str(e))
                if req.deliver_report:
                    journal.record(f"report:{i}", "report", f"第{i}集分镜报告", number=i, video=video, error="内容分析失败，报告未生成")
                log("main", f"[{i}/{len(analysis_videos)}] {video.name}：失败 — {e}")
                if not need_engineering or should_stop():
                    continue
                try:
                    analysis = VideoAnalysis(video, probe_duration_seconds(video), [], [])
                    analysis_ok = False
                    log("delivery", f"{video.name}：场景分析失败，继续直接抽取关键帧生成工程图")
                except Exception as exc:
                    log("delivery", f"{video.name}：无法读取视频，工程图生成失败 — {exc}")
                    continue
            if should_stop():
                break
            if analysis_ok:
                try:
                    cache = out_dir / ".delivery-cache" / f"analysis-{i:04d}.json"
                    save_analysis(analysis, cache)
                    journal.record(f"analysis:{i}", "analysis", f"第{i}集内容分析", number=i, video=video, outputs=[cache])
                    if f'analysis-cache:{i}' in journal.data['steps']:
                        journal.record(f'analysis-cache:{i}', 'analysis', f'第{i}集分析缓存', number=i, video=video, outputs=[cache])
                except Exception as exc:
                    journal.record(f'analysis-cache:{i}', 'analysis', f'第{i}集分析缓存', number=i, video=video, error=str(exc))
                    log('delivery', f'第{i}集分析缓存保存失败 — {type(exc).__name__}：{exc}；继续其他交付')
                ok += 1
                log("main", f"[{i}/{len(analysis_videos)}] {video.name}：完成，{len(analysis.scenes)} 个场景")
            progress(f"{stage} · 生成交付内容", None)
            if req.deliver_report and analysis_ok:
                try:
                    report_title = episode_stem(req.title,i) if video_mode else video.stem
                    path = journal.call(f"report:{i}", "report", f"第{i}集分镜报告",
                        lambda: export_analysis_docx(analysis, out_dir / f"{report_title}_分镜分析.docx", title=f"{report_title} 分镜分析"), number=i, video=video)
                    log("delivery", f"分镜分析报告已生成：{path.name}")
                except Exception as e:
                    journal.record(f"report:{i}", "report", f"第{i}集分镜报告", number=i, video=video, error=str(e))
                    log("delivery", f"{video.stem} 分镜分析报告生成失败 — {e}")
            if req.deliver_clips and not video_mode and analysis_ok:
                _deliver_clips(video, analysis, out_dir, log, should_stop, journal=journal, number=i)
            if need_engineering and i <= MAX_DELIVERY_ART_EPISODES and not should_stop():
                try:
                    if journal.reusable(f"engineering:{i}"):
                        episode = json.loads((engineering_dir / f"episode-{i:04d}.json").read_text(encoding='utf-8'))
                        log('delivery', f'第{i}集工程图已完成，复用校验通过的交付')
                    else:
                        episode = workbench.export_episode(engineering_dir, i, video, analysis, client, log, should_stop, title=req.title, render=req.deliver_engineering)
                    if episode is not None:
                        episodes.append(episode)
                        record_episode(journal, i, video, episode)
                except Exception as exc:
                    journal.record(f"engineering:{i}", "engineering", f"第{i}集 AI工程图", number=i, video=video, error=str(exc))
                    log("delivery", f"{video.name}：分镜工程图生成失败 — {exc}")

    if episodes and not should_stop():
        try:
            path = workbench.export_index(engineering_dir, req.title, episodes)
            log("delivery", f"分镜工程图已生成：{path}（{len(episodes)} 集）")
        except Exception as exc:
            journal.record("index", "index", "工程图索引", error=str(exc))
            log("delivery", f"分镜工程图索引生成失败 — {exc}")

    if req.deliver_cost and not video_mode and not should_stop():
        try:
            entries = cost_service.list_entries()
            path = journal.call('cost','cost','成本配置报告',lambda: export_cost_docx(
                entries, out_dir / f"{_safe_name(req.title)}_成本配置报告.docx",
                template_path=req.cost_template_path, report_profile=req.report_profile or _report_snapshot(),
            ))
            log("delivery", f"成本配置报告已生成：{path.name}（共 {len(entries)} 笔记账）")
        except Exception as e:
            journal.record("cost", "cost", "成本配置报告", error=str(e))
            log("delivery", f"成本报表生成失败 — {e}")

    def asset_task():
        if req.deliver_assets and not should_stop():
            try:
                from .asset_library import export_assets
                export_assets(out_dir, log, should_stop, journal)
            except Exception as exc:
                log("delivery", f"资产库生成失败 — {exc}")
    def demo_task():
        if (req.deliver_workbench or req.deliver_demo_video) and not should_stop():
            try:
                # The recording must include finished scripts/assets, not race their generation.
                if script_future is not None:
                    log("delivery", "工作台：等待分镜脚本完成后整理制作资料，其他交付继续")
                    try:
                        script_future.result()
                    except Exception as error:
                        log("delivery", f"分镜脚本未完成 — {type(error).__name__}：{error}；工作台继续交付已有资料")
                if should_stop():
                    return
                from .demo_video import export_demo, export_workbench
                if req.deliver_workbench:
                    try:
                        journal.call("html-workbench", "html-workbench", "HTML工作台", lambda: export_workbench(
                            out_dir, req.title, videos, should_stop, log, progress), videos=videos)
                    except Exception as exc:
                        if not should_stop():log('delivery',f'HTML工作台生成失败 — {exc}')
                if req.deliver_demo_video and not should_stop():
                    journal.call("demo-video", "demo-video", "工程演示视频", lambda: export_demo(
                        out_dir, req.title, videos, should_stop, log, progress), videos=videos)
            except Exception as exc:
                if not should_stop():
                    log("delivery", f"工程演示视频生成失败 — {exc}")
    def assets_then_demo():
        asset_task()
        demo_task()
    background.submit(assets_then_demo)
    if req.deliver_rails and not should_stop():
        def rail_task():
            try:
                _export_rails(req,out_dir,videos,journal,log,should_stop,progress,episode_numbers=episode_numbers)
            except Exception as error:
                if not should_stop():log('delivery',f'分轨长图交付失败 — {type(error).__name__}：{error}；其他交付继续')
        background.submit(rail_task)

    return ok, failed



def _export_rails(req,out,videos,journal,log,stop,progress,*,episode_numbers=None):
    from .rail_delivery import export_rails
    def action():
        result=export_rails(out,video_sources={n:str(v.resolve()) for n,v in zip(episode_numbers or range(1,len(videos)+1),videos)},
            transcribe_missing=req.rail_transcript,whisper_model=req.whisper_model,
            should_stop=stop,log=log,progress=progress)
        if result['failed']:
            from .delivery_repair import IncompleteDelivery
            raise IncompleteDelivery(f"分轨长图有 {result['failed']} 集未完成，原因见分轨清单.json；已完成图片保留")
        return result['manifest']
    return journal.call('rail-delivery','rail-delivery','分轨长图交付',action,reuse=False,videos=videos,episode_numbers=episode_numbers)


def _deliver_ai_storyboard(req: WorkRequest, out_dir: Path, log: LogFn, *, strict=False, should_stop=lambda: False) -> None:
    from .ai_storyboard.routing import chat_client, route_label
    try:
        client = chat_client()
    except ProviderError as exc:
        log("delivery", f"AI 分镜脚本不可用 — {exc}。"
            "请在「AI 服务配置」配置可用的文字模型，或由管理员启用后台内置文字模型；本次跳过脚本生成。")
        if strict: raise
        return
    log("delivery", f"AI 分镜脚本：开始生成（{route_label(client)}）")
    try:
        board = generate_storyboard(client, req.title, log=log, should_stop=should_stop)
    except ProviderError as e:
        log("delivery", f"AI 分镜脚本生成失败 — {e}")
        if strict: raise
        return
    lines = [f"# {board.title}", "", f"生成时间：{datetime.datetime.now():%Y-%m-%d %H:%M}", ""]
    for s in board.scenes:
        lines += [f"## 分镜 {s.index}", f"- 旁白：{s.narration}", f"- 画面：{s.visual_prompt}", ""]
    path = out_dir / f"AI分镜_{_safe_name(req.title)}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    log("delivery", f"AI 分镜脚本已生成：{path.name}（{len(board.scenes)} 镜）")
    return path


def _deliver_clips(video: Path, analysis, out_dir: Path, log: LogFn, should_stop, *, journal=None, number=0) -> None:
    clips_dir = out_dir / "切片" / video.stem
    scenes = [s for s in analysis.scenes if s.end - s.start >= MIN_CLIP_SECONDS]
    skipped = len(analysis.scenes) - len(scenes)
    log("delivery", f"{video.stem}：按分镜切片，共 {len(scenes)} 段" + (f"（跳过 {skipped} 段过短镜头）" if skipped else ""))
    done = 0
    for n, scene in enumerate(scenes, start=1):
        if should_stop():
            break
        target = clips_dir / f"{video.stem}_镜头{n:03d}.mp4"
        try:
            if journal:
                journal.call(f"sceneclip:{number}:{n}", "sceneclip", target.name,
                    lambda: cut_clip(video, target, scene.start, scene.end), outputs=[target],
                    video=video, target=target, start=scene.start, end=scene.end)
            else:
                cut_clip(video, target, scene.start, scene.end)
            done += 1
        except Exception as e:
            if journal:
                journal.record(f"sceneclip:{number}:{n}", "sceneclip", target.name, video=video, target=target, start=scene.start, end=scene.end, error=str(e))
            log("delivery", f"{target.name} 切片失败 — {getattr(e, 'stderr', None) or e}")
    log("delivery", f"{video.stem}：切片完成 {done}/{len(scenes)} 段 → {clips_dir}")

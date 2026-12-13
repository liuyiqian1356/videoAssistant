"""Durable per-step delivery failures. Repairs never rerun completed steps."""
from __future__ import annotations
import dataclasses
import hashlib
import json
import threading
from pathlib import Path


class IncompleteDelivery(RuntimeError):
    pass


def _json_value(value):
    if isinstance(value, Path):
        return str(value.resolve())
    if dataclasses.is_dataclass(value):
        return {k: _json_value(v) for k, v in dataclasses.asdict(value).items()}
    if isinstance(value, dict):
        return {k: _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    return value


class Journal:
    def __init__(self, path, request=None, *, resume=False):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.resume = resume
        if request is None:
            seen = set()
            while True:
                resolved = self.path.resolve()
                if resolved in seen:
                    raise ValueError("修复记录存在循环引用")
                seen.add(resolved)
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
                if not self.data.get("redirect"):
                    break
                destination = Path(self.data["redirect"]).resolve()
                # Redirects only refer to another work under the same output root.
                if destination.parent.parent != resolved.parent.parent:
                    raise ValueError("修复记录引用不在当前输出目录内")
                self.path = destination
        else:
            self.data = {"version": 1, "request": _json_value(request), "steps": {}}
            self.save()

    def save(self):
        import tempfile
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(self.data, stream, ensure_ascii=False, indent=2)
        try:
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _artifacts(paths):
        artifacts = []
        for path in paths:
            path = Path(path)
            if not path.is_file():
                return []
            if path.is_file():
                digest = hashlib.sha256()
                with path.open('rb') as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b''):
                        digest.update(block)
                artifacts.append(dict(path=str(path.resolve()), size=path.stat().st_size, sha256=digest.hexdigest()))
        return artifacts

    def reusable(self, key):
        if not self.resume:
            return False
        with self.lock:
            step = dict(self.data['steps'].get(key, {}))
        artifacts = step.get('artifacts', [])
        if step.get('status') != 'complete' or not artifacts:
            return False
        try:
            for item in artifacts:
                path = Path(item['path'])
                if not path.is_file() or path.stat().st_size != item['size']:
                    return False
                if self._artifacts([path])[0]['sha256'] != item['sha256']:
                    return False
            return True
        except (OSError, KeyError, IndexError):
            return False

    @staticmethod
    def _pack_result(value):
        if isinstance(value, Path): return {'_path': str(value.resolve())}
        if isinstance(value, tuple): return {'_tuple': [Journal._pack_result(v) for v in value]}
        if isinstance(value, list): return [Journal._pack_result(v) for v in value]
        return value

    @staticmethod
    def _unpack_result(value):
        if isinstance(value, dict) and '_path' in value: return Path(value['_path'])
        if isinstance(value, dict) and '_tuple' in value: return tuple(Journal._unpack_result(v) for v in value['_tuple'])
        if isinstance(value, list): return [Journal._unpack_result(v) for v in value]
        return value

    @staticmethod
    def _result_paths(value):
        if isinstance(value, Path): return [value]
        if isinstance(value, (list, tuple)):
            return [p for v in value for p in Journal._result_paths(v)]
        return []

    def record(self, key, kind, label, *, error="", outputs=(), **details):
        details.pop("artifacts", None)
        artifacts = self._artifacts(outputs) if not error else []
        with self.lock:
            self.data["steps"][key] = dict(kind=kind, label=label, artifacts=artifacts, status="failed" if error else "complete",
                                              error=str(error)[:6000], **_json_value(details))
            self.save()

    def call(self, key, kind, label, action, *, outputs=(), reuse=True, **details):
        if reuse and self.reusable(key):
            return self._unpack_result(self.data['steps'][key].get('result'))
        with self.lock:
            self.data['steps'][key] = dict(kind=kind, label=label, status='running', error='', **_json_value(details))
            self.save()
        try:
            result = action()
        except Exception as exc:
            self.record(key, kind, label, error=str(exc), **details)
            raise
        self.record(key, kind, label, outputs=outputs or self._result_paths(result),
                    result=self._pack_result(result), **details)
        return result

    @property
    def failures(self):
        return [(key, step) for key, step in self.data["steps"].items() if step["status"] == "failed"]


def pending_count(paths):
    total = 0
    seen = set()
    for path in dict.fromkeys(paths):
        try:
            journal = Journal(path)
            resolved = journal.path.resolve()
            if resolved not in seen:
                total += len(journal.failures)
                seen.add(resolved)
        except (OSError, ValueError):
            continue
    return total


def save_analysis(analysis, output):
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_json_value(analysis), ensure_ascii=False), encoding="utf-8")


def load_analysis(path):
    from .storyboard.models import VideoAnalysis, Scene, TranscriptSegment
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for item in data["scenes"]:
        if item.get("frame_path"):
            item["frame_path"] = Path(item["frame_path"])
    return VideoAnalysis(Path(data["video_path"]), data["duration"],
                         [Scene(**s) for s in data["scenes"]], [TranscriptSegment(**s) for s in data["transcript"]])


def record_episode(journal, number, video, episode):
    if episode is None:
        return
    root = journal.path.parent / "AI分镜工程图"
    episode_path = root / f"episode-{number:04d}.json"
    episode_path.write_text(json.dumps(episode, ensure_ascii=False), encoding="utf-8")
    outputs = [episode_path]
    if episode.get('renderPath'):
        outputs.append(root / episode['renderPath'])
    errors = []
    if episode.get("renderError"):
        errors.append("浏览器渲染：" + episode["renderError"])
    failed_shots = [{"index":s.get("index"), "attempts":s.get("analysisAttempts",0),
                     "error":s.get("analysisError", "视觉模型不可用"), "route":s.get("analysisRoute", {})}
                    for s in episode["shots"] if s.get("analysisStatus") != "complete"]
    if failed_shots:
        errors.append("镜头视觉分析未完成：" + "、".join(str(s["index"]) for s in failed_shots))
    journal.record(f"engineering:{number}", "engineering", f"第{number}集 AI工程图", number=number,
                   video=video, failed_shots=failed_shots, outputs=outputs, error="；".join(errors))


def repair_pending(path, log, should_stop=lambda: False, progress=lambda *_: None):
    from . import works
    from .storyboard import package_assets, workbench
    from .ai_storyboard.routing import vision_client
    from .dedup.processor import VideoSettings
    journal = Journal(path)
    data = journal.data["request"].copy()
    for field in ("input_dir", "output_dir", "cost_template_path"):
        if data.get(field): data[field] = Path(data[field])
    if data.get("video_settings"): data["video_settings"] = VideoSettings(**data["video_settings"])
    req = works.WorkRequest(**data)
    out = journal.path.parent
    workbench._BROWSER_FAILURES.pop(str((out / "AI分镜工程图").resolve()), None)
    videos = works.list_videos(req.input_dir)
    priority = {"merge": -1, "video": 0, "analysis": 1, "slices": 2, "editor": 3, "report": 5, "engineering": 6, "index": 7, "asset-catalog": 8, "asset-image": 9, "html-workbench": 10, "demo-video": 11, "rail-delivery": 12, "proof-package": 20}
    snapshot = sorted(journal.failures, key=lambda item: priority.get(item[1]["kind"], 4))
    if not any(step["kind"] == "merge" for _, step in snapshot) and req.merge_episodes > 1:
        videos = works.prepare_episode_groups(videos, out, req.merge_episodes, journal, log, should_stop, progress)
    if req.video_settings and req.video_settings.merge_full_series:
        segments = journal.data["steps"].get("video:full-series-segments", {})
        if segments.get("status") == "complete":
            paths = segments.get("pieces") or [segments.get("video")]
            videos = [Path(p) for p in paths if p]
    for index, (key, step) in enumerate(snapshot, 1):
        if should_stop(): break
        # Another repaired dependency may already have completed this step.
        if journal.data["steps"][key]["status"] != "failed": continue
        label = step["label"]
        if (step["kind"] in ("engineering", "editor")
                and int(step.get("number") or 0) > works.MAX_DELIVERY_ART_EPISODES):
            journal.record(key, step["kind"], label + "（超过前8集上限，按规则跳过）")
            log("delivery", f"跳过修复：{label}（仅生成前 {works.MAX_DELIVERY_ART_EPISODES} 集）")
            continue
        progress(f"修复 {index}/{len(snapshot)} · {label}", None)
        log("delivery", f"开始修复：{label}")
        try:
            kind = step["kind"]
            if kind == "merge":
                works.run_work(req, log, should_stop, progress=progress)
                if should_stop(): break
                return len(Journal(journal.path).failures)
            elif kind == "identity":
                paths = []
                works.run_work(req, log, should_stop, progress=progress, on_journal=paths.append)
                if should_stop(): break
                # Successful naming redirects this preflight record to the real
                # work journal; subsequent repairs target only unfinished steps.
                current = Journal(path)
                if current.path.resolve() == journal.path.resolve():
                    journal = current
                    raise IncompleteDelivery(current.data["steps"][key]["error"])
                return len(current.failures)
            elif kind == 'episode-rerun':
                from .episode_rerun import repair_episode
                repair_episode(journal,key,step,log,should_stop,progress)
            elif kind == 'rail-delivery':
                rail_videos=[Path(p) for p in step.get('videos',[])] or videos
                works._export_rails(req,out,rail_videos,journal,log,should_stop,progress,episode_numbers=step.get('episode_numbers'))
            elif kind == "asset-catalog":
                from .asset_library import export_assets
                export_assets(out, log, should_stop, journal)
            elif kind == "asset-image":
                from .asset_library import generate_asset
                generate_asset(out, step['asset_id'], log, should_stop)
            elif kind == "proof-package":
                # Finalize once, after every dependency repair below.
                continue
            elif kind in ("html-workbench", "demo-video"):
                from .demo_video import export_demo, export_workbench
                export = export_workbench if kind == 'html-workbench' else export_demo
                export(out, req.title, [Path(p) for p in step.get("videos", [])] or videos,
                            should_stop, log, progress)
            elif kind == "poster":
                package_assets.export_poster(req.input_dir, out, req.title, req.generated_synopsis or package_assets.read_text(out,"简介.txt"),
                                             videos[0], log, should_stop, reuse_source=not bool(req.generated_synopsis),
                                             videos=videos, force=True, require_ai=True)
            elif kind in ("engineering", "report", "analysis"):
                n, video = step["number"], Path(step["video"])
                cached = out / ".delivery-cache" / f"analysis-{n:04d}.json"
                if cached.is_file() and kind != "analysis":
                    analysis = load_analysis(cached)
                else:
                    analysis = works.analyze_video(video, out / ".delivery-cache" / f"frames-{n:04d}",
                        whisper_model_size=req.whisper_model, include_transcript=req.mode == works.MODE_WITH_TRANSCRIPT,
                        on_progress=lambda message: log("delivery", message))
                    save_analysis(analysis, cached)
                if kind == "engineering":
                    root = out / "AI分镜工程图"
                    previous_path = root / f"episode-{n:04d}.json"
                    previous = json.loads(previous_path.read_text(encoding="utf-8")) if previous_path.exists() else None
                    needs_ai = previous is None or any(s.get("analysisStatus") != "complete" for s in previous["shots"])
                    client = vision_client() if needs_ai else None
                    episode = workbench.export_episode(root, n, video, analysis, client, log, should_stop, title=req.title, previous=previous, render=req.deliver_engineering)
                    if should_stop(): break
                    record_episode(journal, n, video, episode)
                    step = journal.data["steps"][key]
                    episodes = [item for p in sorted(root.glob("episode-*.json"))
                                if (item := json.loads(p.read_text(encoding="utf-8"))).get("episode", 0)
                                <= works.MAX_DELIVERY_ART_EPISODES]
                    workbench.export_index(root, req.title, episodes)
                    if journal.data["steps"][key]["status"] == "failed":
                        raise IncompleteDelivery(journal.data["steps"][key]["error"])
                elif kind == "report":
                    title = works.episode_stem(req.title,n) if req.mode in works.VIDEO_MODES else video.stem
                    works.export_analysis_docx(analysis, out / f"{title}_分镜分析.docx", title=f"{title} 分镜分析")
            elif kind == "storyboard":
                works._deliver_ai_storyboard(req, out, log, strict=True, should_stop=should_stop)
            elif kind == "video" and req.video_settings and req.video_settings.merge_full_series:
                works.run_work(req, log, should_stop, progress=progress)
                return len(Journal(journal.path).failures)
            elif kind == "video":
                works._run_video_output(req, [Path(step["video"])], out, log, should_stop, progress, journal=journal,
                                        episode_numbers=[step["number"]])
                if journal.data["steps"][key]["status"] == "failed": raise IncompleteDelivery("视频输出仍失败")
            elif kind in ("editor", "slices"):
                n, video = step["number"], Path(step["video"])
                stem = video.stem
                stored_pieces = step.get("pieces") or journal.data["steps"].get(f"slices:{n}", {}).get("pieces", [])
                pieces = [Path(p) for p in stored_pieces]
                if not pieces or not all(p.is_file() for p in pieces):
                    pieces = works.slice_video(video, out / ("素材" if req.deliver_clips else ".delivery-cache/editor-pieces"),
                                               works.DEFAULT_SLICE_SECONDS, prefix=stem, category="素材",
                                               should_stop=should_stop, reuse_existing=True,
                                               encoder_mode=(req.video_settings or works.PRESETS.get(req.mode, works.PRESETS[works.MODE_SMART_DEDUP])).encoder_mode,
                                               on_log=lambda message:log("delivery",message))
                if kind == "editor":
                    from .fablecut_capture import capture_episode
                    if not capture_episode(pieces, out / "工程图输出" / f"{stem}.png", f"{req.title} · 第{n}集", should_stop):
                        break
                step["pieces"] = [str(p) for p in pieces]
            elif kind == "sceneclip":
                works.cut_clip(Path(step["video"]), Path(step["target"]), step["start"], step["end"])
            elif kind == "metadata":
                package_assets.export_metadata(req.input_dir, out, req.title, videos, synopsis=req.generated_synopsis,
                    episode_count=len(videos) if req.mode in works.VIDEO_MODES and (req.merge_episodes > 1 or (req.video_settings and req.video_settings.merge_full_series)) else None)
            elif kind == "cost":
                if req.mode in works.VIDEO_MODES:
                    works.export_cost_png(req.input_dir, out, req.title, str(len(videos)),
                        sum(works.probe_duration_seconds(v) for v in videos), req.cost_template_path, should_stop,
                        reuse_source=not bool(req.generated_synopsis), report_profile=(works._report_snapshot() if (req.report_profile or {}).get("_error") else req.report_profile))
                else:
                    works.export_cost_docx(works.cost_service.list_entries(), out/f"{works._safe_name(req.title)}_成本配置报告.docx", template_path=req.cost_template_path, report_profile=(works._report_snapshot() if (req.report_profile or {}).get("_error") else req.report_profile or works._report_snapshot()))
            elif kind == "index":
                root=out/"AI分镜工程图"
                episodes = [item for p in sorted(root.glob("episode-*.json"))
                            if (item := json.loads(p.read_text(encoding="utf-8"))).get("episode", 0)
                            <= works.MAX_DELIVERY_ART_EPISODES]
                workbench.export_index(root,req.title,episodes)
            else:
                raise IncompleteDelivery("未知修复步骤，请保留失败记录")
            if should_stop(): break
            details = {k:v for k,v in step.items() if k not in ("kind","label","status","error")}
            journal.record(key,kind,label,**details)
            log("delivery", f"修复完成：{label}")
        except Exception as exc:
            details = {k:v for k,v in step.items() if k not in ("kind","label","status","error")}
            journal.record(key,step["kind"],label,error=str(exc),**details)
            log("delivery", f"修复失败：{label} — {exc}")
    if (req.video_settings and req.video_settings.smart_retime and not req.video_settings.merge_full_series
            and any(s['kind']=='video' for _,s in snapshot) and not should_stop()
            and not any(s['kind']=='video' for _,s in journal.failures)):
        # Newly repaired retimed video changes the delivery time axis. Continue
        # through verified checkpoints to fill its analysis and derived outputs.
        works.run_work(req,log,should_stop,progress=progress,resume=True)
    if (req.deliver_proof or any(s["kind"]=="proof-package" for _,s in snapshot)) and not should_stop():
        works._export_proof(dataclasses.replace(req,deliver_proof=True),out,journal,log,should_stop,progress)
    return len(journal.failures)

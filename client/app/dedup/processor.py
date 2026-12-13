"""Local FFmpeg video processing with atomic publication and output checks.

The reference application's Nuitka constants establish these processing
families, but do not expose a complete algorithm. These presets are a local
implementation, not a byte-for-byte reconstruction of that application.
"""
from __future__ import annotations
from ..process_utils import managed_run
from ..process_utils import managed_popen

import dataclasses
import json
import math
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

from ..media_tools import executable
from ..process_utils import hidden_process_options

NORMAL = "普通转码"
SMART = "智能去重"
DEEP = "深度去重"
VIDEO_MODES = (NORMAL, SMART, DEEP)

def quality_args(mbps: float = 6.0, preset: str = "medium") -> tuple[str, ...]:
    # x264 filler makes the requested stream rate measurable even on still scenes.
    # Use filler directly: nal-hrd=cbr is not supported by the MP4 muxer.
    rate = str(round(max(4.2, mbps) * 1_000_000))
    return ("-preset", preset, "-b:v", rate, "-minrate", rate,
            "-maxrate", rate, "-bufsize", str(int(rate) * 2),
            "-x264-params", "filler=1:vbv-init=1", "-pix_fmt", "yuv420p")


VIDEO_QUALITY_ARGS = quality_args()


@dataclasses.dataclass(frozen=True)
class VideoSettings:
    trim_head: float = 0.0
    trim_tail: float = 0.0
    speed: float = 1.0
    crop_percent: float = 0.0
    brightness: float = 0.0
    contrast: float = 1.0
    saturation: float = 1.0
    noise: int = 0
    fps: int = 0
    denoise: float = 0.0
    sharpen: float = 0.3
    gamma: float = 1.0
    deinterlace: str = "auto"
    bitrate_mbps: float = 6.0
    encoder_preset: str = "medium"
    encoder_mode: str = "auto"
    subtitle_device: str = "auto"
    subtitle_temporal: bool = True
    auto_quality: bool = True
    erase_subtitles: bool = False
    subtitle_top: float = 60.0
    subtitle_bottom: float = 98.0
    merge_full_series: bool = False
    long_video_segment_minutes: int = 2
    long_video_min_tail_minutes: int = 2  # legacy 0 also resolves to the 2-minute default

    dedup_strategy: str = "fixed"
    smart_retime: bool = False
    retime_max_cut_seconds: float = 8.0
    retime_whisper_model: str = "small"

    def validate(self) -> None:
        if not isinstance(self.smart_retime,bool) or self.retime_whisper_model not in {'tiny','base','small','medium'}:
            raise ValueError('智能重切开关或转写模型无效')
        if isinstance(self.retime_max_cut_seconds,bool) or not isinstance(self.retime_max_cut_seconds,(int,float)) or not math.isfinite(self.retime_max_cut_seconds) or not 1<=self.retime_max_cut_seconds<=120:
            raise ValueError('智能重切单视频裁剪上限须为1～120秒')
        if self.subtitle_device not in {"auto", "cpu"}:
            raise ValueError("字幕计算设备必须为自动或CPU")
        if self.dedup_strategy not in {"adaptive", "fixed"}:
            raise ValueError("去重策略必须为自适应分段或固定参数")
        values = (self.trim_head, self.trim_tail, self.speed, self.crop_percent,
                  self.brightness, self.contrast, self.saturation, self.denoise,
                  self.sharpen, self.gamma, self.bitrate_mbps, self.subtitle_top, self.subtitle_bottom)
        if not all(math.isfinite(x) for x in values):
            raise ValueError("视频参数必须是有限数值")
        if not (0 <= self.trim_head <= 600 and 0 <= self.trim_tail <= 600):
            raise ValueError("片头和片尾裁剪必须在 0～600 秒之间")
        if not (1 <= self.speed <= 2):
            raise ValueError("倍速必须在 1～2 之间")
        if not (0 <= self.crop_percent <= 10):
            raise ValueError("边缘裁剪必须在 0～10% 之间")
        if not (-0.1 <= self.brightness <= 0.1):
            raise ValueError("亮度必须在 -0.1～0.1 之间")
        if not (0.8 <= self.contrast <= 1.2 and 0.8 <= self.saturation <= 1.2):
            raise ValueError("对比度和饱和度必须在 0.8～1.2 之间")
        if not (isinstance(self.noise, int) and 0 <= self.noise <= 10):
            raise ValueError("噪声强度必须在 0～10 之间")
        if not (0 <= self.denoise <= 4 and 0 <= self.sharpen <= 1):
            raise ValueError("降噪强度必须为 0～4，锐化强度必须为 0～1")
        if not (0.8 <= self.gamma <= 1.3):
            raise ValueError("暗部提亮必须为 0.8～1.3")
        if not (4.2 <= self.bitrate_mbps <= 100):
            raise ValueError("视频码率必须为 4.2～100 Mbps（预留余量保证至少 4 Mbps）")
        if not isinstance(self.erase_subtitles, bool) or not (0 <= self.subtitle_top < self.subtitle_bottom <= 100):
            raise ValueError("字幕识别区域应满足 0 ≤ 顶部 < 底部 ≤ 100%")
        if not isinstance(self.auto_quality, bool):
            raise ValueError("自动画质开关无效")
        if not isinstance(self.merge_full_series, bool):
            raise ValueError("整剧合并设置无效")
        if not isinstance(self.long_video_segment_minutes, int) or isinstance(self.long_video_segment_minutes, bool) or not 2 <= self.long_video_segment_minutes <= 180:
            raise ValueError("长视频分段时长必须为 2～180 分钟")
        if (not isinstance(self.long_video_min_tail_minutes, int) or isinstance(self.long_video_min_tail_minutes, bool)
                or not 0 <= self.long_video_min_tail_minutes <= self.long_video_segment_minutes):
            raise ValueError('末集最低时长应在1分钟至每段时长之间，0表示使用默认2分钟')
        if self.deinterlace not in {"auto", "off", "on"}:
            raise ValueError("去隔行模式无效")
        if self.encoder_mode not in {"auto", "cpu"} or not isinstance(self.subtitle_temporal,bool):
            raise ValueError("编码设备或字幕时序开关无效")
        if self.encoder_preset not in {"fast", "medium", "slow"}:
            raise ValueError("编码速度无效")
        if self.fps != 0 and not (isinstance(self.fps, int) and 25 <= self.fps <= 30):
            raise ValueError("帧率必须为原帧率（0）或 25～30")


PRESETS = {
    NORMAL: VideoSettings(),
    SMART: VideoSettings(speed=1.02, crop_percent=0.5, contrast=1.01, saturation=1.01),
    DEEP: VideoSettings(speed=1.05, crop_percent=1.5, contrast=1.02,
                        saturation=1.03, noise=0, fps=0),
}


class ProcessingCancelled(Exception):
    pass


def probe(path: Path) -> dict:
    result = managed_run(
        [executable("ffprobe"), "-v", "error", "-show_entries",
         "format=duration:stream=codec_type,width,height,bit_rate,avg_frame_rate,start_time,duration,nb_frames,sample_aspect_ratio", "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=30, **hidden_process_options(),
    )
    data = json.loads(result.stdout)
    videos = [s for s in data.get("streams", []) if s.get("codec_type") == "video"]
    if not videos:
        raise ValueError(f"没有视频流：{path.name}")
    duration = float(data["format"]["duration"])
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"视频时长无效：{path.name}")
    audios = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    def seconds(stream, key):
        try:
            value = float(stream.get(key, 0))
            return value if math.isfinite(value) else 0.0
        except (ValueError, TypeError):
            return 0.0
    return {
        "video_duration": seconds(videos[0], "duration"),
        "audio_duration": seconds(audios[0], "duration") if audios else 0.0,
        "video_start": seconds(videos[0], "start_time"),
        "audio_start": seconds(audios[0], "start_time") if audios else 0.0,
        "duration": duration,
        "width": int(videos[0]["width"]), "height": int(videos[0]["height"]),
        "bit_rate": int(videos[0].get("bit_rate", 0) or 0),
        "frame_rate": videos[0].get("avg_frame_rate", "30/1"),
        "sample_aspect_ratio": videos[0].get("sample_aspect_ratio", "1:1"),
        "frame_count": int(videos[0].get("nb_frames", 0)) if str(videos[0].get("nb_frames",0)).isdigit() else 0,
        "has_audio": any(s.get("codec_type") == "audio" for s in data.get("streams", [])),
    }


def _filters(settings: VideoSettings, width: int, height: int) -> list[str]:
    filters = []
    if settings.deinterlace != "off":
        mode = "all" if settings.deinterlace == "on" else "interlaced"
        filters.append(f"bwdif=mode=send_frame:parity=auto:deint={mode}")
    if settings.denoise:
        strength = settings.denoise
        filters.append(f"hqdn3d={strength}:{strength * .75}:{strength * 1.5}:{strength * 1.125}")
    if settings.crop_percent:
        cropped_w = max(2, int(width * (1 - settings.crop_percent / 100) / 2) * 2)
        cropped_h = max(2, int(height * (1 - settings.crop_percent / 100) / 2) * 2)
        filters += [f"crop={cropped_w}:{cropped_h}",
                    f"scale={width // 2 * 2}:{height // 2 * 2}:flags=lanczos"]
    if (settings.brightness, settings.contrast, settings.saturation, settings.gamma) != (0, 1, 1, 1):
        filters.append(f"eq=brightness={settings.brightness}:contrast={settings.contrast}:saturation={settings.saturation}:gamma={settings.gamma}")
    if settings.sharpen:
        filters.append(f"unsharp=5:5:{settings.sharpen}:5:5:0")
    if settings.noise:
        filters.append(f"noise=alls={settings.noise}:allf=t+u")
    filters.append(f"setpts=(PTS-STARTPTS)/{settings.speed}")
    if settings.fps:
        filters.append(f"fps={settings.fps}")
    filters.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    return filters


def output_path(directory: Path, stem: str, mode: str) -> Path:
    base = directory / f"{stem}_{mode}.mp4"
    if not base.exists():
        return base
    for index in range(2, 10000):
        candidate = directory / f"{stem}_{mode}_{index}.mp4"
        if not candidate.exists():
            return candidate
    raise RuntimeError("输出文件名已用尽")


def process_video(source: Path, directory: Path, mode: str, settings: VideoSettings,
                  should_stop: Callable[[], bool] = lambda: False, *,
                  filename: str | None = None,
                  on_progress: Callable[[int], None] | None = None,
                  on_log: Callable[[str], None] = lambda _message: None) -> Path:
    if mode not in VIDEO_MODES:
        raise ValueError(f"未知视频处理模式：{mode}")
    settings.validate()
    from .backend import describe
    backend=describe(settings.dedup_strategy)
    if mode in (SMART,DEEP):on_log(f"去重后端：{backend['engineLabel']}；平台 {backend['systemLabel']} {backend['machine']}；策略 {backend['strategyLabel']}")
    info = probe(source)
    remaining = (info.get("video_duration") or info["duration"]) - settings.trim_head - settings.trim_tail
    if remaining < 0.5:
        raise ValueError(f"裁剪后不足 0.5 秒：{source.name}")
    if should_stop():
        raise ProcessingCancelled()
    if settings.auto_quality:
        from .quality_analysis import recommend
        settings = recommend(source, info, settings, should_stop, on_log)
    ffmpeg = executable("ffmpeg")
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / filename if filename else output_path(directory, source.stem, mode)
    if destination.resolve() == source.resolve() or (destination.exists() and destination.samefile(source)):
        raise ValueError("输出文件与源视频相同，请另选输出目录。")
    read_duration=remaining
    retime=None
    if settings.smart_retime:
        from .. import smart_retime
        proposal=smart_retime.prepare(source,directory,info,settings,should_stop,on_log)
        if proposal['cuts']:
            retime=proposal;remaining=retime['seconds']
    plan = cache_folder = None
    source_state = source.stat()
    if mode in (SMART, DEEP) and settings.dedup_strategy == 'adaptive':
        from . import adaptive
        planning_info=dict(info)
        if retime:planning_info.update(video_duration=remaining+settings.trim_head+settings.trim_tail,retime=retime)
        plan, cache_folder = adaptive.prepare(source, planning_info, settings, mode, directory, should_stop, on_log)
        filter_option = adaptive.filter_file_option(ffmpeg)
        result_path = cache_folder / 'result.json'
        if destination.is_file() and result_path.is_file():
            try:
                cached = json.loads(result_path.read_text(encoding='utf-8'))
                if cached.get('planKey') == plan['key'] and cached.get('outputName') == destination.name and cached.get('outputSHA256') == adaptive.digest(destination, should_stop):
                    from .encoding import check_rate
                    metadata=probe(destination);check_rate(metadata);validate_av_timeline(metadata)
                    if abs(metadata['duration']-plan['clock']['seconds'])>.12:raise ValueError('缓存时长不符')
                    if (metadata['width'],metadata['height'])!=(info['width']//2*2,info['height']//2*2):raise ValueError('缓存尺寸不符')
                    after=source.stat()
                    if (source_state.st_size,source_state.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise ValueError('复用校验期间源视频发生变化')
                    on_log('自适应去重：已完成成片的指纹、码率和音画校验通过，直接复用')
                    if on_progress:on_progress(100)
                    return destination
            except ProcessingCancelled:raise
            except (OSError,ValueError,RuntimeError) as error:on_log('去重成片缓存未采用，重新处理：'+str(error))
    with tempfile.NamedTemporaryFile(prefix=".dedup-render-", suffix=".mp4",
                                     dir=directory, delete=False) as handle:
        staged = Path(handle.name)
    filters = _filters(settings, info["width"], info["height"])
    script_path = staged.with_suffix('.filter')
    receipt_path = staged.with_suffix('.receipt.json')
    expected = plan['clock']['seconds'] if plan else remaining / settings.speed
    if plan:
        try:
            filters = adaptive.filters(plan, settings, info['width'], info['height'], filters)
            script_path.write_text(','.join(filters), encoding='utf-8')
        except BaseException:
            staged.unlink(missing_ok=True);script_path.unlink(missing_ok=True)
            raise
    audio=None
    if info["has_audio"]:
        audio = "asetpts=PTS-STARTPTS,aresample=48000:async=1000:first_pts=0"
        if settings.speed != 1:
            audio += f",atempo={settings.speed}"
        audio += (f",apad,atrim=end_sample={plan['clock']['audioSamples']},asetpts=N/SR/TB" if plan else f",apad,atrim=duration={expected:.9f},asetpts=N/SR/TB")
    if retime:
        try:script_path.write_text(smart_retime.graph(retime,filters,audio),encoding='utf-8')
        except BaseException:
            staged.unlink(missing_ok=True);script_path.unlink(missing_ok=True);raise
        from .adaptive import filter_file_option
        complex_option='-/filter_complex' if filter_file_option(ffmpeg).startswith('-/') else '-filter_complex_script'
        filter_args=[complex_option,str(script_path),'-map','[retimeVideo]','-map','[retimeAudio]']
    else:
        filter_args=['-map','0:v:0','-map','0:a:0?',*( [filter_option,str(script_path)] if plan else ['-vf',','.join(filters)] )]
    command = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
               "-y", *(["-ss", f"{settings.trim_head:.6f}"] if settings.trim_head else []), "-t", f"{read_duration:.6f}",
               "-i", str(source), *filter_args, "-c:v", "libx264", *quality_args(max(settings.bitrate_mbps, info.get("bit_rate", 0) / 1_000_000), settings.encoder_preset),
               "-pix_fmt", "yuv420p"]
    if audio:
        command += [*(['-af',audio] if not retime else []),'-c:a','aac','-b:a','192k']
    progress_path = staged.with_suffix(".progress")
    if on_progress:
        command += ["-progress", str(progress_path), "-stats_period", "0.25"]
    command += ["-movflags", "+faststart", str(staged)]
    def run(command):
        progress_offset = last_percent = 0
        progress_path.unlink(missing_ok=True)
        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as errors:
            process = managed_popen(command, stdout=subprocess.DEVNULL, stderr=errors,
                                       **hidden_process_options())
            try:
                while process.poll() is None:
                    if should_stop():
                        process.terminate()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                        raise ProcessingCancelled()
                    if on_progress and progress_path.exists():
                        with progress_path.open("rb") as updates:
                            updates.seek(progress_offset)
                            for line in updates:
                                if not line.endswith(b"\n"):
                                    break
                                progress_offset += len(line)
                                key, _, value = line.strip().partition(b"=")
                                if key == b"out_time_us" and value.lstrip(b"-").isdigit():
                                    percent = min(99, int(int(value) / (expected * 10_000)))
                                    if percent > last_percent:
                                        last_percent = percent
                                        on_progress(int(percent*.65) if settings.erase_subtitles else percent)
                    time.sleep(0.15)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            if process.returncode:
                errors.seek(0)
                raise RuntimeError(errors.read()[-2000:].strip() or f"FFmpeg 退出码 {process.returncode}")

    def validate():
        rendered = probe(staged)
        if abs(rendered["duration"] - expected) > max(0.6, expected * 0.03):
            raise RuntimeError(f"输出时长异常：预期 {expected:.2f} 秒，实际 {rendered['duration']:.2f} 秒")
        if info["has_audio"] and not rendered["has_audio"]:
            raise RuntimeError("输出缺少音轨")
        if (rendered['width'],rendered['height']) != (info['width']//2*2,info['height']//2*2):
            raise RuntimeError("输出分辨率与预期不一致")
        if plan and rendered.get('frame_count') and rendered['frame_count']!=plan['clock']['frames']:
            raise RuntimeError(f"输出帧数异常：预期 {plan['clock']['frames']}，实际 {rendered['frame_count']}")
        validate_av_timeline(rendered, "转码成片")
        return rendered

    try:
        from .encoding import encode
        encode(command, run, validate, mode=settings.encoder_mode, preset=settings.encoder_preset,
               size=(info["width"]//2*2, info["height"]//2*2), should_stop=should_stop, log=on_log)
        if settings.erase_subtitles:
            from ..subtitle_erase.engine import erase_video
            repaired = staged.with_name(staged.stem + '.clean.mp4')
            try:
                erase_video(staged, repaired, settings, should_stop, on_log,
                            lambda value: on_progress(65+int(value*.34)) if on_progress else None,
                            destination.with_suffix('.subtitle-report.json'))
                os.replace(repaired, staged)
            finally:
                repaired.unlink(missing_ok=True)
        # The final subtitle pass is also checked before publication.
        final_metadata=validate()
        from .encoding import check_rate
        check_rate(final_metadata)
        if plan:
            diagnostics=adaptive.assess(source,staged,plan,should_stop,on_log)
            if diagnostics['qualityFailures']:
                raise RuntimeError('自适应去重画质校验未通过：'+'；'.join(diagnostics['qualityFailures']))
            after=source.stat()
            if (source_state.st_size,source_state.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
                raise RuntimeError('处理期间源视频发生变化，未发布成片，请重新运行')
            from ..project_store import write_json
            receipt=dict(engine=adaptive.VERSION,backend=backend,planKey=plan['key'],sourceSHA256=plan['sourceSHA256'],outputName=destination.name,
                         outputSHA256=adaptive.digest(staged,should_stop),clock=plan['clock'],metadata=final_metadata,diagnostics=diagnostics)
            write_json(receipt_path,receipt)
        if should_stop():raise ProcessingCancelled()
        os.replace(staged, destination)
        if settings.smart_retime:
            try:
                from ..project_store import write_json
                write_json(destination.with_suffix('.smart-retime.json'),proposal)
            except OSError as error:on_log('智能重切计划报告保存失败，成片已保留：'+str(error))
        if plan:
            try:
                os.replace(receipt_path,destination.with_suffix('.dedup-report.json'))
                write_json(cache_folder/'result.json',receipt)
            except OSError as error:
                # Published media is valid; prevent an older receipt describing newer bytes.
                destination.with_suffix('.dedup-report.json').unlink(missing_ok=True)
                on_log('去重诊断报告保存失败，已保留校验通过的成片：'+str(error))
        if on_progress:
            on_progress(100)
        return destination
    finally:
        staged.unlink(missing_ok=True)
        progress_path.unlink(missing_ok=True)
        script_path.unlink(missing_ok=True)
        receipt_path.unlink(missing_ok=True)


def validate_av_timeline(info, label="输出视频", tolerance=.12):
    """Reject timestamp drift; this does not claim to detect semantic lip sync."""
    if not info.get('has_audio'):
        return
    video, audio = info.get('video_duration', 0), info.get('audio_duration', 0)
    if video and audio and abs(video-audio)>tolerance:
        raise RuntimeError(f'{label}音视频时间轴不一致：画面 {video:.3f} 秒，音轨 {audio:.3f} 秒，差 {audio-video:+.3f} 秒')
    offset=info.get('audio_start',0)-info.get('video_start',0)
    if abs(offset)>tolerance:
        raise RuntimeError(f'{label}音视频起点不一致：音轨相对画面 {offset:+.3f} 秒')

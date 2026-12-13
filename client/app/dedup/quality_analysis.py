"""Conservative, bounded frame sampling for per-video enhancement defaults.

These metrics are heuristics, not a blur/noise classifier. Flat frames are
excluded, and uncertain/failed analysis leaves the user's settings intact.
"""
from __future__ import annotations
from ..process_utils import managed_run

import dataclasses
import subprocess

import cv2
import numpy as np

from ..media_tools import executable
from ..process_utils import hidden_process_options


def recommend(source, info, settings, should_stop, log):
    from .processor import ProcessingCancelled

    samples = []
    start = settings.trim_head
    duration = info['duration'] - start - settings.trim_tail
    for fraction in (.15, .38, .62, .85):
        if should_stop():
            raise ProcessingCancelled()
        try:
            result = managed_run(
                [executable('ffmpeg'), '-v', 'error', '-nostdin', '-ss', str(start + duration * fraction),
                 '-i', str(source), '-frames:v', '1', '-vf', 'scale=512:512:force_original_aspect_ratio=decrease',
                 '-f', 'image2pipe', '-vcodec', 'mjpeg', '-threads', '1', '-'],
                capture_output=True, timeout=8, check=True, **hidden_process_options())
            frame = cv2.imdecode(np.frombuffer(result.stdout, np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
            low, high = np.percentile(gray, [5, 95])
            if high - low < 25:  # titles, fades and flat frames are unreliable
                continue
            smooth = cv2.GaussianBlur(gray, (3, 3), 0)
            gradient = cv2.magnitude(cv2.Sobel(smooth, cv2.CV_32F, 1, 0), cv2.Sobel(smooth, cv2.CV_32F, 0, 1))
            flat = gradient <= np.percentile(gradient, 35)
            residual = (gray - smooth)[flat]
            noise = float(np.median(np.abs(residual - np.median(residual))) * 1.4826)
            sharpness = float(cv2.Laplacian(smooth, cv2.CV_32F).var())
            saturation = float(np.median(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[:, :, 1]))
            samples.append((float(np.median(gray)), float(high-low), noise, sharpness, saturation))
        except (OSError, subprocess.SubprocessError, ValueError, cv2.error):
            continue
    if should_stop():
        raise ProcessingCancelled()
    if len(samples) < 2:
        log('画质自动检测：有效画面不足，沿用当前画质参数')
        return settings
    brightness, contrast, noise, sharpness, saturation = np.median(samples, axis=0)
    # Avoid strong temporal smoothing and aggressive sharpening of noisy footage.
    denoise = 1.2 if noise > 3 else .6 if noise > 1.8 else 0.0
    sharpen = .2 if denoise else .5 if sharpness < 45 else .3 if sharpness < 120 else .1
    gamma = 1.06 if brightness < 65 else 1.0
    contrast_gain = 1.03 if contrast < 115 else 1.0
    saturation_gain = 1.04 if 20 < saturation < 65 else 1.0
    try:
        num, den = info.get('frame_rate', '30/1').split('/')
        fps = float(num) / float(den)
    except (ValueError, ZeroDivisionError):
        fps = 30
    bitrate = round(max(settings.bitrate_mbps, info.get('bit_rate', 0) / 1e6,
                        min(60, info['width'] * info['height'] * max(24, fps) * .1 / 1e6)), 1)
    result = dataclasses.replace(settings, denoise=denoise, sharpen=sharpen, gamma=gamma,
                                 brightness=0, contrast=contrast_gain, saturation=saturation_gain,
                                 bitrate_mbps=bitrate)
    log(f'画质自动检测（{len(samples)} 帧，启发式）：噪点指标 {noise:.1f}、清晰度指标 {sharpness:.0f}；'
        f'采用降噪 {denoise}、锐化 {sharpen}、提亮 {gamma}、对比度 {contrast_gain}、'
        f'饱和度 {saturation_gain}、视频码率 {bitrate} Mbps；编码 {settings.encoder_preset}')
    return result

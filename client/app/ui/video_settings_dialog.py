"""Settings editor for the local video processing modes."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from ..dedup.processor import PRESETS, VideoSettings


FIELDS = (
    ("trim_head", "片头裁剪（秒）"),
    ("trim_tail", "片尾裁剪（秒）"),
    ("speed", "播放倍速（1～2）"),
    ("crop_percent", "边缘裁剪（%）"),
    ("brightness", "亮度（-0.1～0.1）"),
    ("contrast", "对比度（0.8～1.2）"),
    ("saturation", "饱和度（0.8～1.2）"),
    ("noise", "额外加噪（0～10，建议 0）"),
    ("denoise", "降噪强度（0～4，0 关闭）"),
    ("sharpen", "锐化强度（0～1）"),
    ("gamma", "暗部提亮（0.8～1.3）"),
    ("deinterlace", "去梳齿 / 隔行画面"),
    ("bitrate_mbps", "视频码率（Mbps，最低 4.2）"),
    ("encoder_preset", "编码速度 / 压缩效率"),
    ("fps", "输出帧率（0 保留原帧率）"),
    ("encoder_mode", "编码设备"),
)


def edit_video_settings(parent, mode: str, current: VideoSettings | None) -> VideoSettings | None:
    window = tk.Toplevel(parent)
    window.title(f"{mode}参数")
    window.transient(parent.winfo_toplevel())
    window.resizable(False, False)
    variables = {}
    frame = ttk.Frame(window, padding=18)
    frame.pack(fill="both", expand=True)
    choices = {
        "deinterlace": {"auto": "自动（仅处理标记隔行的帧）", "off": "关闭", "on": "强制去梳齿"},
        "encoder_mode": {"auto": "自动（硬件优先，失败回退CPU）", "cpu": "CPU（libx264）"},
        "encoder_preset": {"fast": "快速", "medium": "均衡（推荐）", "slow": "精细（更慢）"},
    }
    auto_var = tk.BooleanVar(value=(current or PRESETS[mode]).auto_quality)
    ttk.Checkbutton(frame, text="自动检测画质（逐集抽帧，自动设置降噪、锐化、亮度、色彩与码率）",
                    variable=auto_var).grid(row=9, column=0, columnspan=4, sticky="w", pady=(10, 0))
    erase_var = tk.BooleanVar(value=(current or PRESETS[mode]).erase_subtitles)
    top_var = tk.StringVar(value=str((current or PRESETS[mode]).subtitle_top))
    bottom_var = tk.StringVar(value=str((current or PRESETS[mode]).subtitle_bottom))
    subtitles = ttk.Frame(frame)
    subtitles.grid(row=10, column=0, columnspan=4, sticky="ew", pady=(10,0))
    ttk.Checkbutton(subtitles, text="整片字幕擦除（本地 AI，处理较慢）", variable=erase_var).pack(side="left")
    ttk.Label(subtitles, text="识别区域：距顶部").pack(side="left", padx=(12,0))
    ttk.Entry(subtitles, textvariable=top_var, width=5).pack(side="left")
    ttk.Label(subtitles, text="% 至").pack(side="left")
    ttk.Entry(subtitles, textvariable=bottom_var, width=5).pack(side="left")
    ttk.Label(subtitles, text="%；仅擦除区域内识别到的文字").pack(side="left")
    temporal_var = tk.BooleanVar(value=(current or PRESETS[mode]).subtitle_temporal)
    ttk.Checkbutton(frame,text="字幕时序稳定（运动补偿，减少闪烁；切镜和字幕变化时自动重置）",
                    variable=temporal_var).grid(row=11,column=0,columnspan=4,sticky="w",pady=(8,0))
    preset_var = tk.StringVar(value="自定义")
    ttk.Label(frame, text="画质方案").grid(row=0, column=0, sticky="w")
    selector = ttk.Combobox(frame, textvariable=preset_var, state="readonly", width=28,
                           values=("保真（关闭增强）", "轻度增强", "噪点 / 压缩块较多", "灰暗 / 色彩寡淡", "运动边缘有梳齿"))
    selector.grid(row=0, column=1, sticky="ew", pady=(0, 12))
    for index, (field, label) in enumerate(FIELDS):
        row, col = index % 8 + 1, index // 8 * 2
        ttk.Label(frame, text=label).grid(row=row, column=col, sticky="w", pady=5, padx=(12 if col else 0, 0))
        variable = tk.StringVar()
        variables[field] = variable
        if field in choices:
            control = ttk.Combobox(frame, textvariable=variable, state="readonly", width=27,
                                   values=tuple(choices[field].values()))
        else:
            control = ttk.Entry(frame, textvariable=variable, width=16)
        control.grid(row=row, column=col + 1, sticky="ew", padx=(12, 0), pady=5)

    def fill(settings: VideoSettings):
        auto_var.set(settings.auto_quality)
        erase_var.set(settings.erase_subtitles)
        temporal_var.set(settings.subtitle_temporal)
        top_var.set(str(settings.subtitle_top))
        bottom_var.set(str(settings.subtitle_bottom))
        for field, _label in FIELDS:
            value = getattr(settings, field)
            variables[field].set(choices[field][value] if field in choices else str(value))

    fill(current or PRESETS[mode])

    def apply_quality(_event=None):
        auto_var.set(False)
        adjustments = {
            "保真（关闭增强）": dict(denoise=0, sharpen=0, gamma=1, brightness=0, contrast=1, saturation=1, deinterlace="off"),
            "轻度增强": dict(denoise=0, sharpen=.3, gamma=1, brightness=0, contrast=1.02, saturation=1.03, deinterlace="auto"),
            "噪点 / 压缩块较多": dict(denoise=1.5, sharpen=.2, gamma=1, brightness=0, contrast=1, saturation=1, deinterlace="auto"),
            "灰暗 / 色彩寡淡": dict(denoise=0, sharpen=.25, gamma=1.08, brightness=.01, contrast=1.04, saturation=1.08, deinterlace="auto"),
            "运动边缘有梳齿": dict(denoise=0, sharpen=.2, gamma=1, brightness=0, contrast=1, saturation=1, deinterlace="on"),
        }
        for field, value in adjustments[preset_var.get()].items():
            variables[field].set(choices[field][value] if field in choices else str(value))

    selector.bind("<<ComboboxSelected>>", apply_quality)
    ttk.Label(frame, text="自动检测开启时覆盖下方画质参数；需要手动调整时请关闭。\n先降噪，再提亮调色，最后温和锐化。降噪过强会涂抹细节，锐化过强会出现白边。\n"
              "自动去梳齿依赖视频隔行标记；标记不正确时可选强制。真实运动拖影无法靠锐化恢复。\n"
              "6 Mbps 约 45 MB / 分钟（另计音频）；高清高帧率素材可提高码率。",
              foreground="#64748b", wraplength=780).grid(row=12, column=0, columnspan=4, sticky="w", pady=(14, 0))
    result = None

    def save():
        nonlocal result
        try:
            values = {"auto_quality": auto_var.get(), "erase_subtitles": erase_var.get(),
                      "subtitle_temporal": temporal_var.get(), "subtitle_top": float(top_var.get()), "subtitle_bottom": float(bottom_var.get())}
            for field, _ in FIELDS:
                raw = variables[field].get()
                if field in choices:
                    values[field] = next(key for key, label in choices[field].items() if label == raw)
                else:
                    values[field] = int(raw) if field in {"noise", "fps"} else float(raw)
            candidate = VideoSettings(**values)
            candidate.validate()
        except (ValueError, TypeError) as exc:
            messagebox.showwarning("参数有误", str(exc), parent=window)
            return
        result = candidate
        window.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=13, column=0, columnspan=4, sticky="ew", pady=(14, 0))
    ttk.Button(buttons, text="恢复默认", command=lambda: fill(PRESETS[mode])).pack(side="left")
    ttk.Button(buttons, text="取消", command=window.destroy).pack(side="right")
    ttk.Button(buttons, text="保存", command=save).pack(side="right", padx=8)
    window.grab_set()
    window.wait_window()
    return result

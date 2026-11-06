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
    ("noise", "噪声强度（0～10）"),
    ("fps", "输出帧率（0 保留原帧率）"),
)


def edit_video_settings(parent, mode: str, current: VideoSettings | None) -> VideoSettings | None:
    window = tk.Toplevel(parent)
    window.title(f"{mode}参数")
    window.transient(parent.winfo_toplevel())
    window.resizable(False, False)
    variables = {}
    frame = ttk.Frame(window, padding=18)
    frame.pack(fill="both", expand=True)
    for row, (field, label) in enumerate(FIELDS):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=4)
        variable = tk.StringVar()
        variables[field] = variable
        ttk.Entry(frame, textvariable=variable, width=16).grid(row=row, column=1, padx=(12, 0), pady=4)

    def fill(settings: VideoSettings):
        for field, _label in FIELDS:
            variables[field].set(str(getattr(settings, field)))

    fill(current or PRESETS[mode])
    result = None

    def save():
        nonlocal result
        try:
            values = {field: (int(variables[field].get()) if field in {"noise", "fps"}
                              else float(variables[field].get())) for field, _ in FIELDS}
            candidate = VideoSettings(**values)
            candidate.validate()
        except (ValueError, TypeError) as exc:
            messagebox.showwarning("参数有误", str(exc), parent=window)
            return
        result = candidate
        window.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=len(FIELDS), column=0, columnspan=2, sticky="ew", pady=(14, 0))
    ttk.Button(buttons, text="恢复默认", command=lambda: fill(PRESETS[mode])).pack(side="left")
    ttk.Button(buttons, text="取消", command=window.destroy).pack(side="right")
    ttk.Button(buttons, text="保存", command=save).pack(side="right", padx=8)
    window.grab_set()
    window.wait_window()
    return result

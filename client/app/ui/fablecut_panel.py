"""Launch the bundled FableCut multi-track editor in the default browser."""
from __future__ import annotations

import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from ..fablecut_service import FableCutService
from . import theme


class FableCutPanel(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=(28, 22))
        self.service = FableCutService()
        self._closing = False
        self.status_var = tk.StringVar(value="编辑器尚未启动")
        self.start_btn = None
        self.stop_btn = None

        ttk.Label(self, text="多轨视频剪辑", style="Title.TLabel").pack(anchor="w", pady=(0, 14))
        card = ttk.Frame(self, style="Card.TFrame", padding=20)
        card.pack(fill="both", expand=True)
        ttk.Label(card, text="FableCut 剪辑器", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            card,
            text=("在本机浏览器中打开多轨时间线编辑器。支持剪切与编组、字幕和标题、转场、滤镜、关键帧、"
                  "竖屏与方形画布，以及 MP4 导出。工程和媒体保存在本机。"),
            style="Muted.TLabel", wraplength=760, justify="left",
        ).pack(anchor="w", pady=(8, 18))

        buttons = ttk.Frame(card, style="Card.TFrame")
        buttons.pack(anchor="w")
        self.start_btn = ttk.Button(buttons, text="启动并打开剪辑器", style="Accent.TButton",
                                    command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(buttons, text="停止服务", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0))
        ttk.Label(card, textvariable=self.status_var, style="Card.TLabel", wraplength=760).pack(
            anchor="w", pady=(18, 6)
        )
        ttk.Label(
            card,
            text=("Windows 与 macOS 安装包已内置剪辑运行时；Linux 源码运行需要 Node.js 18+。"
                  "首次使用 AI 抠像需联网下载模型。编辑器导出文件位于本机 FableCut 数据目录的 exports 文件夹。"),
            style="Muted.TLabel", wraplength=760, justify="left",
        ).pack(anchor="w", pady=(8, 0))

    def start(self):
        self.start_btn.configure(state="disabled")
        self.status_var.set("正在启动本地剪辑服务…")

        def worker():
            try:
                if self._closing:
                    return
                url = self.service.start()
                if self._closing:
                    self.service.stop()
                    return
                self.after(0, lambda: self._started(url))
            except Exception as exc:
                if not self._closing:
                    self.after(0, lambda error=str(exc): self._failed(error))

        threading.Thread(target=worker, name="fablecut-start", daemon=True).start()

    def _started(self, url: str):
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="normal")
        self.status_var.set(f"剪辑器已启动：{url}")
        webbrowser.open(url)

    def _failed(self, error: str):
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.status_var.set("启动失败")
        messagebox.showerror("FableCut 启动失败", error, parent=self)

    def stop(self):
        self.service.stop()
        self.stop_btn.configure(state="disabled")
        self.status_var.set("编辑服务已停止；工程与媒体仍保存在本机。")

    def shutdown(self):
        self._closing = True
        self.service.shutdown()

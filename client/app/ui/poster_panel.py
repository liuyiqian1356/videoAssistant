"""Standalone poster generation using the delivery poster pipeline."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..storyboard.package_assets import POSTER_IMAGE_EXTS, export_poster, find_cover_image, read_text
from .ai_config_dialog import run_config_dialog
from . import theme


class PosterPanel(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=24)
        style = ttk.Style(self)
        style.configure("PosterConfig.TButton", background="#dbeafe", foreground="#174ea6",
                        font=theme.FONT_BOLD, padding=(18, 10))
        style.map("PosterConfig.TButton",
                  background=[("pressed", "#bfdbfe"), ("active", "#c7ddfd")],
                  foreground=[("!disabled", "#174ea6")])
        style.configure("PosterGenerate.TButton", background=theme.ACCENT, foreground="#ffffff",
                        font=theme.FONT_BOLD, padding=(22, 10))
        style.map("PosterGenerate.TButton",
                  background=[("disabled", "#b8c9ec"), ("pressed", theme.ACCENT_HOVER),
                              ("active", theme.ACCENT_HOVER)],
                  foreground=[("disabled", "#f8fafc"), ("!disabled", "#ffffff")])
        self.source = tk.StringVar()
        self.destination = tk.StringVar()
        self.cover = tk.StringVar()
        self.title = tk.StringVar()
        self.status = tk.StringVar(value="选择包含封面或视频的作品目录。")
        self.events = queue.Queue()
        self.running = False
        self.closed = False
        ttk.Label(self, text="独立海报生成", style="Title.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 18))
        for row, (label, variable, action) in enumerate((
            ("作品素材目录", self.source, self.choose_source),
            ("海报保存目录", self.destination, self.choose_destination),
        ), 1):
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="w", pady=8)
            ttk.Entry(self, textvariable=variable).grid(row=row, column=1, sticky="ew", padx=10)
            ttk.Button(self, text="选择目录", command=action).grid(row=row, column=2)
        ttk.Label(self, text="参考封面（可选）").grid(row=3, column=0, sticky="w", pady=8)
        ttk.Entry(self, textvariable=self.cover).grid(row=3, column=1, sticky="ew", padx=10)
        ttk.Button(self, text="选择图片", command=self.choose_cover).grid(row=3, column=2)
        ttk.Label(self, text="海报剧名").grid(row=4, column=0, sticky="w", pady=8)
        ttk.Entry(self, textvariable=self.title).grid(row=4, column=1, columnspan=2, sticky="ew", padx=(10, 0))
        ttk.Label(self, text="剧情简介（可选）").grid(row=5, column=0, sticky="nw", pady=8)
        self.synopsis = tk.Text(self, height=5, wrap="word")
        self.synopsis.grid(row=5, column=1, columnspan=2, sticky="ew", padx=(10, 0))
        actions = ttk.Frame(self)
        actions.grid(row=6, column=0, columnspan=3, sticky="w", pady=18)
        self.generate_button = ttk.Button(actions, text="生成海报", style="PosterGenerate.TButton",
                                          width=13, command=self.generate)
        self.generate_button.pack(side="left", padx=(0, 12))
        config_border = tk.Frame(actions, background="#93b4ec", padx=1, pady=1)
        config_border.pack(side="left")
        ttk.Button(config_border, text="配置海报模型与提示词", style="PosterConfig.TButton",
                   command=lambda: run_config_dialog(self)).pack()
        ttk.Label(self, textvariable=self.status, wraplength=700).grid(row=7, column=0, columnspan=3, sticky="w")
        self.columnconfigure(1, weight=1)
        self.after(120, self.poll)

    def choose_source(self):
        folder = filedialog.askdirectory(parent=self, title="选择作品素材目录")
        if folder:
            path = Path(folder)
            self.source.set(folder)
            self.destination.set(str(path / "海报生成"))
            self.title.set(path.name)
            detected = find_cover_image(path, path.name)
            self.cover.set(str(detected) if detected else "")
            self.synopsis.delete("1.0", "end")
            self.synopsis.insert("1.0", read_text(path, "简介.txt"))

    def choose_cover(self):
        file = filedialog.askopenfilename(parent=self, title="选择参考封面",
            filetypes=[("图片", "*.jpg *.jpeg *.jgp *.jfif *.png *.webp *.bmp"), ("所有文件", "*.*")])
        if file:
            self.cover.set(file)

    def choose_destination(self):
        folder = filedialog.askdirectory(parent=self, title="选择海报保存目录")
        if folder:
            self.destination.set(folder)

    def generate(self):
        source = Path(self.source.get().strip()).expanduser()
        target = Path(self.destination.get().strip()).expanduser()
        title = self.title.get().strip()
        synopsis = self.synopsis.get("1.0", "end-1c").strip()
        cover = Path(self.cover.get().strip()).expanduser() if self.cover.get().strip() else None
        if not source.is_dir() or not str(self.destination.get()).strip() or not title:
            messagebox.showwarning("信息不完整", "请选择素材、保存目录并填写剧名。", parent=self)
            return
        if source.resolve() == target.resolve():
            messagebox.showwarning("保存目录", "请另选保存目录，避免覆盖原封面。", parent=self)
            return
        videos = sorted(path for path in source.iterdir() if path.suffix.lower() in {".mp4", ".mov", ".mkv", ".m4v"})
        if cover and (not cover.is_file() or cover.suffix.lower() not in POSTER_IMAGE_EXTS):
            messagebox.showwarning("参考封面", "请选择有效的 JPG、PNG、WebP 或 BMP 图片。", parent=self)
            return
        if not videos and not find_cover_image(source, title) and not cover:
            messagebox.showwarning("缺少素材", "目录中需要有封面图片或视频。", parent=self)
            return
        self.running = True
        self.generate_button.configure(state="disabled")
        self.status.set("正在生成海报…")

        def worker():
            try:
                target.mkdir(parents=True, exist_ok=True)
                export_poster(source, target, title, synopsis or title, videos[0] if videos else source,
                              lambda _channel, message: self.events.put(("log", message)),
                              lambda: self.closed, reuse_source=False, videos=videos, force=True,
                              require_ai=True, regenerate_image=True, cover_path=cover)
                self.events.put(("done", str(target / "海报.jpg")))
            except Exception as exc:
                self.events.put(("error", str(exc)))
        threading.Thread(target=worker, daemon=True, name="poster-generation").start()

    def poll(self):
        if self.closed:
            return
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "log":
                    self.status.set(value)
                else:
                    self.running = False
                    self.generate_button.configure(state="normal")
                    self.status.set(("海报已生成：" if kind == "done" else "生成失败：") + value)
                    if kind == "error":
                        messagebox.showerror("海报生成失败", value, parent=self)
        except queue.Empty:
            pass
        self.after(120, self.poll)

    def shutdown(self):
        self.closed = True

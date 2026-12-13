"""Standalone fixed-duration video slicing page."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..dedup.processor import ProcessingCancelled
from ..source_catalog import VIDEO_EXTS
from ..video_slicer import slice_video
from . import theme
from .log_style import configure_log, log_tags


class FixedSlicePanel(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=(28, 22))
        self.files: list[Path] = []
        self.output_var = tk.StringVar()
        self.seconds_var = tk.StringVar(value="10")
        self.prefix_var = tk.StringVar(value="片段")
        self.category_var = tk.StringVar(value="素材")
        self.status_var = tk.StringVar(value="就绪")
        self.events: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self._closed = False
        self._worker = None
        self.running = False

        ttk.Label(self, text="导出定长素材", style="Title.TLabel").pack(anchor="w", pady=(0, 14))
        card = ttk.Frame(self, style="Card.TFrame", padding=18)
        card.pack(fill="both", expand=True)
        actions = ttk.Frame(card)
        actions.pack(fill="x")
        ttk.Button(actions, text="选择视频…", command=self.add_files).pack(side="left")
        ttk.Button(actions, text="导入文件夹…", command=self.add_folder).pack(side="left", padx=8)
        ttk.Button(actions, text="清空列表", command=self.clear_files).pack(side="left")
        self.listbox = tk.Listbox(card, height=8, selectmode="extended")
        self.listbox.pack(fill="both", expand=True, pady=(10, 14))

        options = ttk.Frame(card)
        options.pack(fill="x")
        ttk.Label(options, text="素材时长（秒）").grid(row=0, column=0, sticky="w")
        ttk.Entry(options, textvariable=self.seconds_var, width=10).grid(row=1, column=0, sticky="w", pady=(4, 10))
        ttk.Label(options, text="文件名前缀").grid(row=0, column=1, sticky="w", padx=(16, 0))
        ttk.Entry(options, textvariable=self.prefix_var, width=18).grid(row=1, column=1, padx=(16, 0), pady=(4, 10))
        ttk.Label(options, text="分类名").grid(row=0, column=2, sticky="w", padx=(16, 0))
        ttk.Entry(options, textvariable=self.category_var, width=18).grid(row=1, column=2, padx=(16, 0), pady=(4, 10))
        ttk.Label(options, text="输出目录").grid(row=2, column=0, columnspan=3, sticky="w")
        ttk.Entry(options, textvariable=self.output_var).grid(row=3, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        ttk.Button(options, text="选择目录", command=self.choose_output).grid(row=3, column=3, padx=(8, 0))
        options.grid_columnconfigure(2, weight=1)

        bar = ttk.Frame(card)
        bar.pack(fill="x", pady=(14, 8))
        self.start_btn = ttk.Button(bar, text="导出素材", style="Accent.TButton", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(bar, text="停止", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=8)
        ttk.Label(bar, textvariable=self.status_var, style="Muted.TLabel").pack(side="left", padx=8)
        self.log = tk.Text(card, height=7, state="disabled", wrap="word", bg="#fafbfd",
                           fg=theme.TEXT, relief="flat")
        configure_log(self.log)
        self.log.pack(fill="both", expand=True)

    def _add(self, paths):
        known = set(self.files)
        for path in paths:
            if path.is_file() and path.suffix.lower() in VIDEO_EXTS and path not in known:
                self.files.append(path)
                known.add(path)
        self.files.sort(key=lambda path: str(path).casefold())
        self.listbox.delete(0, "end")
        for path in self.files:
            self.listbox.insert("end", str(path))
        self.status_var.set(f"已选择 {len(self.files)} 个视频")

    def set_files(self, paths, output: Path):
        self._add(paths)
        self.output_var.set(str(output))

    def add_files(self):
        paths = filedialog.askopenfilenames(title="选择视频")
        self._add(Path(path) for path in paths)

    def add_folder(self):
        folder = filedialog.askdirectory(title="导入视频文件夹")
        if folder:
            self._add(Path(folder).rglob("*"))
            if not self.output_var.get():
                self.output_var.set(str(Path(folder) / "素材"))

    def clear_files(self):
        self.files.clear()
        self.listbox.delete(0, "end")
        self.status_var.set("就绪")

    def choose_output(self):
        folder = filedialog.askdirectory(title="选择切片输出目录")
        if folder:
            self.output_var.set(folder)

    def _log(self, message: str):
        self.log.configure(state="normal")
        self.log.insert("end", message + "\n", log_tags(message))
        self.log.see("end")
        self.log.configure(state="disabled")

    def start(self):
        if self.running:
            return
        if not self.files:
            messagebox.showwarning("提示", "请先选择视频")
            return
        output = self.output_var.get().strip()
        if not output:
            messagebox.showwarning("提示", "请先选择输出目录")
            return
        try:
            seconds = float(self.seconds_var.get())
            if not 0.5 <= seconds <= 3600:
                raise ValueError()
        except ValueError:
            messagebox.showwarning("提示", "每片秒数必须在 0.5～3600 之间")
            return
        files = list(self.files)
        prefix, category = self.prefix_var.get(), self.category_var.get()
        self.stop_event.clear()
        self.running = True
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.status_var.set("切片中…")

        def worker():
            succeeded = failed = pieces = 0
            for index, path in enumerate(files, start=1):
                if self.stop_event.is_set():
                    break
                self.events.put(("log", f"[{index}/{len(files)}] {path.name}：开始"))
                try:
                    output_paths = slice_video(path, Path(output), seconds, prefix, category,
                                               self.stop_event.is_set,
                                               lambda piece: self.events.put(("log", f"已生成：{piece}")),
                                               on_log=lambda message:self.events.put(("log",message)))
                    succeeded += 1
                    pieces += len(output_paths)
                except ProcessingCancelled:
                    self.events.put(("log", "已停止；未完成的临时片段已清理"))
                    break
                except Exception as exc:
                    failed += 1
                    self.events.put(("log", f"{path.name}：失败 — {exc}"))
            self.events.put(("done", (succeeded, failed, pieces)))

        self._worker = threading.Thread(target=worker, daemon=True)
        self._worker.start()
        self.after(100, self._drain)

    def stop(self):
        self.stop_event.set()
        self.status_var.set("正在停止…")

    def _drain(self):
        if self._closed:
            return
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "log":
                    self._log(payload)
                else:
                    succeeded, failed, pieces = payload
                    self.running = False
                    self.start_btn.configure(state="normal")
                    self.stop_btn.configure(state="disabled")
                    self.status_var.set(f"结束：{succeeded} 个视频、{pieces} 个片段；失败 {failed}")
        except queue.Empty:
            pass
        if self.running:
            self.after(100, self._drain)

    def shutdown(self):
        self._closed = True
        self.stop_event.set()
        if self._worker and self._worker.is_alive():
            self._worker.join(timeout=0.2)

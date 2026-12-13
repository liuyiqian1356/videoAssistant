"""Scan source folders and send selected series to the batch work page."""
from __future__ import annotations

import json
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from ..source_catalog import Series, scan
from . import theme


class SourceScanPanel(ttk.Frame):
    def __init__(self, master, on_use: Callable[[Path, list[Series], Path], None],
                 on_slice: Callable[[list[Series], Path], None]):
        super().__init__(master, padding=(28, 22))
        self.on_use = on_use
        self.on_slice = on_slice
        self.root_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self._output_manual = False
        self.status_var = tk.StringVar(value="选择源目录后扫描")
        self.series: list[Series] = []
        self._closed = False
        self._scan_generation = 0
        self._scan_results = queue.Queue()
        self._scan_timer = None
        self.bind('<Destroy>',lambda event:self.shutdown() if event.widget is self else None,add='+')
        self._scanning = False
        self._scanned_root = None

        ttk.Label(self, text="源内容扫描", style="Title.TLabel").pack(anchor="w", pady=(0, 14))
        card = ttk.Frame(self, style="Card.TFrame", padding=18)
        card.pack(fill="x")
        ttk.Label(card, text="源目录", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Entry(card, textvariable=self.root_var).grid(row=1, column=0, sticky="ew", pady=(4, 8))
        ttk.Button(card, text="选择目录", command=self.choose_root).grid(row=1, column=1, padx=(8, 0))
        ttk.Label(card, text="输出目录", style="Card.TLabel").grid(row=2, column=0, sticky="w")
        ttk.Entry(card, textvariable=self.output_var).grid(row=3, column=0, sticky="ew", pady=(4, 8))
        ttk.Button(card, text="选择目录", command=self.choose_output).grid(row=3, column=1, padx=(8, 0))
        self.scan_btn = ttk.Button(card, text="重新扫描", style="Accent.TButton", command=self.refresh)
        self.scan_btn.grid(row=4, column=0, sticky="w", pady=(6, 0))
        card.grid_columnconfigure(0, weight=1)

        results = ttk.Frame(self, style="Card.TFrame", padding=18)
        results.pack(fill="both", expand=True, pady=(14, 0))
        ttk.Label(results, text="扫描结果", style="Section.TLabel").pack(anchor="w")
        ttk.Label(results, textvariable=self.status_var, style="Muted.TLabel").pack(anchor="w", pady=(4, 8))
        self.tree = ttk.Treeview(results, columns=("videos", "intro", "poster"), show="tree headings", selectmode="extended")
        self.tree.heading("#0", text="作品")
        self.tree.heading("videos", text="视频")
        self.tree.heading("intro", text="简介")
        self.tree.heading("poster", text="封面")
        self.tree.column("#0", width=350, stretch=True)
        for col in ("videos", "intro", "poster"):
            self.tree.column(col, width=80, anchor="center", stretch=False)
        self.tree.pack(fill="both", expand=True)
        actions = ttk.Frame(results)
        actions.pack(fill="x", pady=(12, 0))
        ttk.Button(actions, text="导出清单 JSON", command=self.export_manifest).pack(side="left")
        ttk.Button(actions, text="处理选中作品", style="Accent.TButton", command=self.use_selection).pack(side="right")
        ttk.Button(actions, text="切片选中作品", command=self.slice_selection).pack(side="right", padx=(0, 8))

    def choose_root(self):
        chosen = filedialog.askdirectory(title="选择源目录")
        if chosen:
            self.root_var.set(chosen)
            if not self._output_manual:
                # Each generated work folder is created beside the source
                # series folders, without an intermediate “输出” directory.
                self.output_var.set(str(Path(chosen)))
            self.refresh()

    def choose_output(self):
        chosen = filedialog.askdirectory(title="选择输出目录")
        if chosen:
            self.output_var.set(chosen)
            self._output_manual = True

    def refresh(self):
        if not self.root_var.get().strip():
            messagebox.showwarning("提示", "请先选择源目录")
            return
        root = Path(self.root_var.get().strip())
        self._scan_generation += 1
        generation = self._scan_generation
        self._scanning = True
        self.series = []
        self._scanned_root = None
        self.tree.delete(*self.tree.get_children())
        self.scan_btn.configure(state="disabled")
        self.status_var.set("正在扫描素材目录…")
        def worker():
            try:
                self._scan_results.put((generation, root, scan(root), None))
            except Exception as exc:
                self._scan_results.put((generation, root, [], str(exc)))
        threading.Thread(target=worker, daemon=True, name="source-scan").start()
        if self._scan_timer is None:
            self._scan_timer = self.after(100, self._poll_scan)

    def _poll_scan(self):
        if self._scan_timer is not None:self.after_cancel(self._scan_timer)
        self._scan_timer = None
        if self._closed:
            return
        try:
            while True:
                generation, root, series, error = self._scan_results.get_nowait()
                if generation != self._scan_generation:
                    continue
                self._scanning = False
                self.scan_btn.configure(state="normal")
                if root != Path(self.root_var.get().strip()):
                    self.status_var.set("目录已变更，请重新扫描")
                    continue
                if error:
                    self.status_var.set("扫描失败，请检查目录后重试")
                    messagebox.showwarning("扫描失败", error, parent=self)
                    continue
                self.series = series
                self._scanned_root = root
                for index, item in enumerate(series):
                    self.tree.insert("", "end", iid=str(index), text=item.name,
                                     values=(len(item.videos), "有" if item.intro else "无", "有" if item.poster else "无"))
                total = sum(len(item.videos) for item in series)
                self.status_var.set(f"识别 {len(series)} 个作品、{total} 个视频；可多选作品后送到批量处理")
        except queue.Empty:
            pass
        if self._scanning:
            self._scan_timer = self.after(100, self._poll_scan)

    def shutdown(self):
        self._closed = True
        if self._scan_timer is not None:
            self.after_cancel(self._scan_timer)

    def _selected(self) -> list[Series]:
        if self._scanned_root != Path(self.root_var.get().strip()):
            return []
        return [self.series[int(i)] for i in self.tree.selection()]

    def export_manifest(self):
        if not self.series:
            messagebox.showwarning("提示", "请先扫描源目录")
            return
        target = filedialog.asksaveasfilename(title="导出源内容清单", defaultextension=".json",
                                              initialfile="源内容清单.json", filetypes=[("JSON", "*.json")])
        if target:
            Path(target).write_text(json.dumps([item.to_dict() for item in self.series],
                                               ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            self.status_var.set(f"清单已导出：{target}")

    def use_selection(self):
        selected = self._selected()
        if not selected:
            messagebox.showwarning("提示", "请先选择至少一个作品")
            return
        output = Path(self.output_var.get().strip())
        if not str(output) or str(output) == ".":
            messagebox.showwarning("提示", "请先填写输出目录")
            return
        self.on_use(Path(self.root_var.get().strip()), selected, output)

    def slice_selection(self):
        selected = self._selected()
        if not selected:
            messagebox.showwarning("提示", "请先选择至少一个作品")
            return
        output = self.output_var.get().strip()
        if not output:
            messagebox.showwarning("提示", "请先填写输出目录")
            return
        self.on_slice(selected, Path(output) / "素材")

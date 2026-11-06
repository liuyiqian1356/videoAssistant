"""Video storyboard-analysis tab: pick a video, run scene-detect + OCR +
(optional) Whisper transcript, export to .docx.

Runs the analysis in a background thread -- this is the one tab where
that actually matters, since scene detection + OCR + transcription on a
real video can take anywhere from several seconds to a few minutes, and
none of the other tabs do anything that slow. Progress messages cross the
thread boundary through a plain queue.Queue and get drained on the main
thread via Tk's `after()`, which is the standard safe pattern -- Tk
widgets must only be touched from the main thread.
"""
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..storyboard.export import export_docx
from ..storyboard.pipeline import analyze_video

WHISPER_MODELS = ["tiny", "base", "small", "medium"]


class StoryboardFrame(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=16)

        self.video_var = tk.StringVar()
        self.model_var = tk.StringVar(value="small")
        self.transcript_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="（未分析）")
        self.analysis = None
        self._queue: queue.Queue = queue.Queue()
        self._running = False

        row = 0
        ttk.Label(self, text="视频文件：").grid(row=row, column=0, sticky="w")
        ttk.Entry(self, textvariable=self.video_var, width=50).grid(row=row, column=1, sticky="we")
        ttk.Button(self, text="选择…", command=self.choose_video).grid(row=row, column=2)

        row += 1
        ttk.Label(self, text="Whisper 模型：").grid(row=row, column=0, sticky="w", pady=(6, 0))
        ttk.Combobox(self, textvariable=self.model_var, values=WHISPER_MODELS, width=10, state="readonly").grid(
            row=row, column=1, sticky="w", pady=(6, 0)
        )
        ttk.Checkbutton(self, text="包含音频转写", variable=self.transcript_var).grid(
            row=row, column=2, sticky="w", pady=(6, 0)
        )

        row += 1
        btns = ttk.Frame(self)
        btns.grid(row=row, column=0, columnspan=3, pady=10, sticky="w")
        self.run_button = ttk.Button(btns, text="开始分析", command=self.start_analysis)
        self.run_button.pack(side="left")
        ttk.Button(btns, text="导出 Word 报告", command=self.export).pack(side="left", padx=(8, 0))

        row += 1
        ttk.Label(self, textvariable=self.status_var, wraplength=500, justify="left").grid(
            row=row, column=0, columnspan=3, sticky="w"
        )

        row += 1
        self.tree = ttk.Treeview(self, columns=("time", "ocr"), show="headings", height=12)
        self.tree.heading("time", text="时间段")
        self.tree.heading("ocr", text="画面文字")
        self.tree.column("time", width=120)
        self.tree.column("ocr", width=380)
        self.tree.grid(row=row, column=0, columnspan=3, sticky="nsew")

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(row, weight=1)

    def choose_video(self):
        f = filedialog.askopenfilename(filetypes=[("视频文件", "*.mp4 *.mov *.mkv *.avi"), ("所有文件", "*.*")])
        if f:
            self.video_var.set(f)

    def start_analysis(self):
        if self._running:
            return
        video = self.video_var.get().strip()
        if not video:
            messagebox.showwarning("提示", "请先选择视频文件")
            return

        self._running = True
        self.run_button.config(state="disabled")
        self.status_var.set("开始分析…")
        self.tree.delete(*self.tree.get_children())

        frames_dir = Path(video).with_suffix("") / "frames"
        model_size = self.model_var.get()
        include_transcript = self.transcript_var.get()

        def worker():
            try:
                analysis = analyze_video(
                    Path(video),
                    frames_dir,
                    whisper_model_size=model_size,
                    include_transcript=include_transcript,
                    on_progress=lambda msg: self._queue.put(("progress", msg)),
                )
                self._queue.put(("done", analysis))
            except Exception as e:  # surface to the UI instead of dying silently in the thread
                self._queue.put(("error", str(e)))

        threading.Thread(target=worker, daemon=True).start()
        self.after(100, self._drain_queue)

    def _drain_queue(self):
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "progress":
                    self.status_var.set(payload)
                elif kind == "done":
                    self._on_done(payload)
                elif kind == "error":
                    self._on_error(payload)
        except queue.Empty:
            pass

        if self._running:
            self.after(100, self._drain_queue)

    def _on_done(self, analysis):
        self._running = False
        self.run_button.config(state="normal")
        self.analysis = analysis
        self.status_var.set(f"完成，共 {len(analysis.scenes)} 个场景")
        for s in analysis.scenes:
            self.tree.insert("", "end", values=(f"{s.start:.1f}s-{s.end:.1f}s", s.ocr_text))

    def _on_error(self, message):
        self._running = False
        self.run_button.config(state="normal")
        self.status_var.set(f"失败：{message}")
        messagebox.showerror("分析失败", message)

    def export(self):
        if self.analysis is None:
            messagebox.showwarning("提示", "请先完成一次分析")
            return
        path = filedialog.asksaveasfilename(defaultextension=".docx", filetypes=[("Word 文档", "*.docx")])
        if not path:
            return
        out = export_docx(self.analysis, path)
        messagebox.showinfo("完成", f"已导出到 {out}")

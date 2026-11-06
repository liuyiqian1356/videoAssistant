"""JianYing-automation tab. Windows + a real JianYing install only --
everywhere else this renders as a disabled placeholder rather than
pretending to work. See app/jianying/README.md before touching the
Windows branch; it has never run against a real JianYing window.
"""
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..jianying.models import ProjectSpec
from ..jianying.selectors import SelectorConfigError
from ..jianying.selectors import load as load_selectors

SELECTOR_CONFIG_PATH = Path.home() / ".config" / "AppNamePlaceholder" / "jianying_selectors.json"


class JianYingFrame(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=16)

        if sys.platform != "win32":
            ttk.Label(
                self,
                text=(
                    "剪映自动化仅支持 Windows（需要本机装有剪映专业版）。\n"
                    "当前系统不支持，这个 tab 只是占位。\n\n"
                    "代码骨架在 app/jianying/，用假后端测过流程编排逻辑，\n"
                    "真实的控件选择器（app/jianying/selectors.template.json）\n"
                    "还需要在真实 Windows + 剪映环境里用 Accessibility Insights\n"
                    "之类的工具抓取后填入。"
                ),
                justify="left",
            ).grid(sticky="w")
            return

        self._build_windows_ui()

    def _build_windows_ui(self):
        self.exe_var = tk.StringVar()
        self.title_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.media_paths: list[Path] = []
        self.status_var = tk.StringVar()

        row = 0
        ttk.Label(self, text="剪映专业版 exe 路径：").grid(row=row, column=0, sticky="w")
        ttk.Entry(self, textvariable=self.exe_var, width=50).grid(row=row, column=1, sticky="we")
        ttk.Button(self, text="选择…", command=self.choose_exe).grid(row=row, column=2)

        row += 1
        ttk.Label(self, text="项目标题：").grid(row=row, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(self, textvariable=self.title_var, width=30).grid(row=row, column=1, sticky="w", pady=(6, 0))

        row += 1
        ttk.Button(self, text="选择素材文件…", command=self.choose_media).grid(row=row, column=0, sticky="w", pady=(6, 0))
        self.media_label = ttk.Label(self, text="（未选择）")
        self.media_label.grid(row=row, column=1, sticky="w", pady=(6, 0))

        row += 1
        ttk.Label(self, text="导出到：").grid(row=row, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(self, textvariable=self.output_var, width=50).grid(row=row, column=1, sticky="we", pady=(6, 0))
        ttk.Button(self, text="选择…", command=self.choose_output).grid(row=row, column=2, pady=(6, 0))

        row += 1
        ttk.Button(self, text="运行", command=self.run_workflow).grid(row=row, column=0, pady=10, sticky="w")

        row += 1
        ttk.Label(self, textvariable=self.status_var, wraplength=500, justify="left").grid(
            row=row, column=0, columnspan=3, sticky="w"
        )

        self.grid_columnconfigure(1, weight=1)

    def choose_exe(self):
        f = filedialog.askopenfilename(filetypes=[("可执行文件", "*.exe")])
        if f:
            self.exe_var.set(f)

    def choose_media(self):
        files = filedialog.askopenfilenames()
        if files:
            self.media_paths = [Path(f) for f in files]
            self.media_label.config(text=f"已选择 {len(self.media_paths)} 个文件")

    def choose_output(self):
        f = filedialog.asksaveasfilename(defaultextension=".mp4")
        if f:
            self.output_var.set(f)

    def run_workflow(self):
        if not self.exe_var.get() or not self.media_paths or not self.output_var.get():
            messagebox.showwarning("提示", "exe 路径、素材文件、导出路径都要填")
            return

        try:
            selectors = load_selectors(SELECTOR_CONFIG_PATH)
        except SelectorConfigError as e:
            messagebox.showerror(
                "缺少选择器配置",
                f"{e}\n\n模板在 app/jianying/selectors.template.json，"
                f"复制一份到 {SELECTOR_CONFIG_PATH} 并填入真实值。",
            )
            return

        # Imported here, not at module top, so this tab still loads (and
        # shows the non-Windows placeholder) on macOS/Linux dev machines
        # even though pywinauto only exists for Windows.
        from ..jianying import workflow
        from ..jianying.controller import JianYingController
        from ..jianying.pywinauto_backend import PywinautoBackend

        spec = ProjectSpec(
            title=self.title_var.get() or "未命名项目",
            media_paths=self.media_paths,
            output_path=Path(self.output_var.get()),
        )

        diag_dir = SELECTOR_CONFIG_PATH.parent / "diagnostics"
        backend = PywinautoBackend()
        controller = JianYingController(backend, selectors, diagnostics_dir=diag_dir)

        self.status_var.set("运行中…")
        self.update_idletasks()
        result = workflow.run(controller, self.exe_var.get(), spec)

        if result.ok:
            self.status_var.set(f"完成，已导出到 {result.output_path}")
        else:
            failed = result.failed_step
            self.status_var.set(
                f"失败于步骤「{failed.step}」：{failed.message}\n诊断信息已保存到 {diag_dir}"
            )

"""Entry point: license gate, then the main window (sidebar shell, one
page per tool -- see app/ui/shell.py).

python -m app.main   (dev)
Nuitka onefile build calls this same module -- see build_onefile.md.
"""
import re
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .branding import APP_NAME, APP_VERSION, DISCLAIMER
from .license import gate
from .ocr_rename import engine
from .ui.activation_dialog import run_activation_flow
from .ui import theme
from .ui.shell import Shell

DEFAULT_PATTERN = r"(?P<name>[A-Za-z0-9一-鿿_-]{4,60})"


def ensure_licensed() -> bool:
    state = gate.check_on_startup()
    if state.status == gate.OK:
        return True
    if state.status == gate.NEEDS_ACTIVATION:
        return run_activation_flow()
    if state.status == gate.LOCKED_OUT:
        reason = {"revoked": "授权已被吊销", "expired": "授权已到期"}.get(state.detail, "授权状态异常")
        messagebox.showerror("需要重新激活", f"{reason}。点击确定后可输入有效卡密重新激活。")
        return run_activation_flow(reason=reason)
    return False


class MainWindow(ttk.Frame):
    """The OCR-rename tool. Geometry management (grid/pack, or being added
    to a ttk.Notebook as a tab) is the caller's job, not this class's --
    that's what lets the same frame work standalone or as one tab among
    several."""

    def __init__(self, master):
        super().__init__(master, padding=16)

        self.folder_var = tk.StringVar()
        self.pattern_var = tk.StringVar(value=DEFAULT_PATTERN)
        self.results: list[engine.RenameResult] = []

        row = 0
        ttk.Label(self, text="文件夹：").grid(row=row, column=0, sticky="w")
        ttk.Entry(self, textvariable=self.folder_var, width=50).grid(row=row, column=1, sticky="we")
        ttk.Button(self, text="选择…", command=self.choose_folder).grid(row=row, column=2)

        row += 1
        ttk.Label(self, text="命名规则（正则，命名组 name）：").grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))

        row += 1
        ttk.Entry(self, textvariable=self.pattern_var, width=60).grid(row=row, column=0, columnspan=3, sticky="we")

        row += 1
        btns = ttk.Frame(self)
        btns.grid(row=row, column=0, columnspan=3, pady=10, sticky="w")
        ttk.Button(btns, text="预览", command=self.preview).pack(side="left")
        ttk.Button(btns, text="执行改名", command=self.apply).pack(side="left", padx=(8, 0))

        row += 1
        self.tree = ttk.Treeview(self, columns=("new", "status"), show="headings", height=14)
        self.tree.heading("new", text="新文件名/错误")
        self.tree.heading("status", text="状态")
        self.tree.grid(row=row, column=0, columnspan=3, sticky="nsew")
        self.tree.column("new", width=360)
        self.tree.column("status", width=80)

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(row, weight=1)

    def choose_folder(self):
        d = filedialog.askdirectory()
        if d:
            self.folder_var.set(d)

    def _files(self):
        folder = self.folder_var.get().strip()
        if not folder:
            messagebox.showwarning("提示", "请先选择文件夹")
            return []
        return list(engine.iter_candidate_files(Path(folder)))

    def preview(self):
        try:
            pattern = re.compile(self.pattern_var.get())
        except re.error as e:
            messagebox.showerror("规则错误", f"正则表达式无效：{e}")
            return
        if "name" not in pattern.groupindex:
            messagebox.showerror("规则错误", "正则必须包含命名组 (?P<name>...)")
            return

        files = self._files()
        if not files:
            return
        self.tree.delete(*self.tree.get_children())
        self.results = []
        for f in files:
            result = engine.plan_rename(f, pattern)
            self.results.append(result)
            label = str(result.target.name) if result.ok else result.message
            self.tree.insert("", "end", iid=str(f), values=(label, "待确认" if result.ok else "失败"))

    def apply(self):
        if not self.results:
            messagebox.showwarning("提示", "请先点击“预览”")
            return
        applied, failed = 0, 0
        for result in self.results:
            if not result.ok:
                failed += 1
                continue
            final = engine.apply_rename(result)
            iid = str(result.source)
            if final.ok:
                applied += 1
                self.tree.item(iid, values=(str(final.target.name), "已改名"))
            else:
                failed += 1
                self.tree.item(iid, values=(final.message, "失败"))
        messagebox.showinfo("完成", f"成功 {applied} 个，失败 {failed} 个")


def main():
    if not ensure_licensed():
        sys.exit(1)

    root = tk.Tk()
    root.title(f"{APP_NAME} · {APP_VERSION}  |  {DISCLAIMER}")
    root.geometry("1180x780")
    root.minsize(980, 680)
    theme.apply(root)
    shell = Shell(root)
    root.protocol("WM_DELETE_WINDOW", lambda: (shell.shutdown(), root.destroy()))

    root.mainloop()


if __name__ == "__main__":
    main()

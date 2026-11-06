"""Cost-ledger tab: add entries, see category totals, export to .docx."""
import datetime
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from ..cost_report import service, word_export

CATEGORIES = ["AI 调用", "OCR", "素材/版权", "其它"]


class CostReportFrame(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=16)

        self.date_var = tk.StringVar(value=datetime.date.today().isoformat())
        self.category_var = tk.StringVar(value=CATEGORIES[0])
        self.desc_var = tk.StringVar()
        self.amount_var = tk.StringVar()

        row = 0
        ttk.Label(self, text="日期：").grid(row=row, column=0, sticky="w")
        ttk.Entry(self, textvariable=self.date_var, width=12).grid(row=row, column=1, sticky="w")
        ttk.Label(self, text="类别：").grid(row=row, column=2, sticky="w")
        ttk.Combobox(self, textvariable=self.category_var, values=CATEGORIES, width=12).grid(
            row=row, column=3, sticky="w"
        )

        row += 1
        ttk.Label(self, text="说明：").grid(row=row, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(self, textvariable=self.desc_var, width=40).grid(
            row=row, column=1, columnspan=2, sticky="we", pady=(6, 0)
        )
        ttk.Label(self, text="金额：").grid(row=row, column=3, sticky="e", pady=(6, 0))
        ttk.Entry(self, textvariable=self.amount_var, width=10).grid(row=row, column=4, sticky="w", pady=(6, 0))

        row += 1
        btns = ttk.Frame(self)
        btns.grid(row=row, column=0, columnspan=5, pady=10, sticky="w")
        ttk.Button(btns, text="记一笔", command=self.add_entry).pack(side="left")
        ttk.Button(btns, text="删除选中", command=self.delete_selected).pack(side="left", padx=(8, 0))
        ttk.Button(btns, text="导出 Word 报表", command=self.export).pack(side="left", padx=(8, 0))

        row += 1
        self.tree = ttk.Treeview(
            self, columns=("date", "category", "desc", "amount"), show="headings", height=14
        )
        for col, text, width in [
            ("date", "日期", 90),
            ("category", "类别", 90),
            ("desc", "说明", 280),
            ("amount", "金额", 80),
        ]:
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width)
        self.tree.grid(row=row, column=0, columnspan=5, sticky="nsew")

        row += 1
        self.total_var = tk.StringVar()
        ttk.Label(self, textvariable=self.total_var).grid(row=row, column=0, columnspan=5, sticky="w", pady=(6, 0))

        self.grid_rowconfigure(row - 1, weight=1)
        self.grid_columnconfigure(2, weight=1)

        self.refresh()

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        entries = service.list_entries()
        for e in entries:
            self.tree.insert(
                "", "end", iid=e.id, values=(e.date, e.category, e.description, f"{e.amount:.2f} {e.currency}")
            )
        self.total_var.set(f"合计：{service.grand_total(entries):.2f}（{len(entries)} 条）")

    def add_entry(self):
        try:
            amount = float(self.amount_var.get())
        except ValueError:
            messagebox.showerror("金额错误", "金额必须是数字")
            return
        if not self.desc_var.get().strip():
            messagebox.showwarning("提示", "请填写说明")
            return
        service.add_entry(self.date_var.get().strip(), self.category_var.get(), self.desc_var.get().strip(), amount)
        self.desc_var.set("")
        self.amount_var.set("")
        self.refresh()

    def delete_selected(self):
        for iid in self.tree.selection():
            service.delete_entry(iid)
        self.refresh()

    def export(self):
        entries = service.list_entries()
        if not entries:
            messagebox.showwarning("提示", "还没有任何记录")
            return
        path = filedialog.asksaveasfilename(defaultextension=".docx", filetypes=[("Word 文档", "*.docx")])
        if not path:
            return
        out = word_export.export_docx(entries, path)
        messagebox.showinfo("完成", f"已导出到 {out}")

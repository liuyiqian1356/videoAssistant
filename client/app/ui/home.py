"""Task-oriented entry point; tools share the same lazy workspaces as the sidebar."""
from tkinter import ttk
from . import theme


class HomePage(ttk.Frame):
    def __init__(self, master, navigate):
        super().__init__(master, padding=(28, 24))
        self.columnconfigure(0, weight=1)
        ttk.Label(self, text="开始使用", style="Title.TLabel").grid(row=0, sticky="w")
        ttk.Label(self, text="处理已有视频，或按需使用创作工具。", foreground=theme.MUTED).grid(row=1, sticky="w", pady=(8, 18))
        primary = ttk.Frame(self, style="Card.TFrame", padding=20)
        primary.grid(row=2, sticky="ew")
        ttk.Label(primary, text="从素材到完整交付", style="Section.TLabel").pack(anchor="w")
        description = ttk.Label(primary, text="选择素材与处理方式 → 勾选交付内容 → 按需合并分段 → 开始处理。",
                                style="Muted.TLabel", wraplength=700, justify="left")
        description.pack(anchor="w", pady=(10, 14))
        actions = ttk.Frame(primary, style="Card.TFrame")
        actions.pack(anchor="w")
        for label, target, accent in (("处理一个作品", "single", True),("批量处理", "batch", False),("先扫描素材", "source", False)):
            ttk.Button(actions, text=label, style="Accent.TButton" if accent else "TButton",
                       command=lambda key=target: navigate(key)).pack(side="left", padx=(0, 8))
        tools = ttk.Frame(self)
        tools.grid(row=3, sticky="ew", pady=14)
        tools.columnconfigure((0, 1), weight=1, uniform="home")
        for i, (title, description, target) in enumerate((
            ("剪辑与素材", "多轨剪辑、高光钩子、定长素材与集序重排。", "fablecut"),
            ("字幕与声音", "字幕准备、人工校对与重烧；分离人声和伴奏。", "subtitles"),
            ("分镜与海报", "编辑已有分镜与资产，独立制作海报、脚本和分轨图。", "project"),
            ("报审与成本", "维护报审资料、检查制作证明，或手动登记成本。", "report_proof"),
        )):
            row,col=divmod(i,2)
            card=ttk.Frame(tools,style="Card.TFrame",padding=18)
            card.grid(row=row,column=col,sticky="nsew",padx=(0,6) if col==0 else (6,0),pady=5)
            ttk.Label(card,text=title,style="Section.TLabel").pack(anchor="w")
            hint=ttk.Label(card,text=description,style="Muted.TLabel",wraplength=300,justify="left")
            hint.pack(anchor="w",pady=(8,12))
            ttk.Button(card,text="打开工作区",command=lambda key=target:navigate(key)).pack(anchor="w")
        footer=ttk.Frame(self);footer.grid(row=4,sticky="ew")
        ttk.Button(footer,text="配置 AI 模型",command=lambda:navigate('ai')).pack(side='left')
        ttk.Button(footer,text="查看任务与修复记录",command=lambda:navigate('tasks')).pack(side='left',padx=8)
        tip=ttk.Label(self,text="绿色日志表示成功，红色表示失败。任务结束后，可仅修复未完成的步骤。",foreground=theme.MUTED,wraplength=700,justify='left')
        tip.grid(row=5,sticky='ew',pady=(12,0))
        self.rowconfigure(6,weight=1)

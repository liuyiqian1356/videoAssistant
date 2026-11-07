"""Task-oriented entry point; all processing pages remain lazy-loaded."""
from tkinter import ttk
from ..branding import APP_NAME, APP_VERSION, DISCLAIMER
from . import theme


class HomePage(ttk.Frame):
    def __init__(self, master, navigate):
        super().__init__(master, padding=(28, 24))
        self.columnconfigure(0, weight=1)
        ttk.Label(self, text="开始创作", style="Title.TLabel").grid(row=0, sticky="w")
        ttk.Label(self, text="从素材到成片与交付文件，在一个工作流里完成。", foreground=theme.MUTED).grid(row=1, sticky="w", pady=(8, 22))
        primary = ttk.Frame(self, style="Card.TFrame", padding=22)
        primary.grid(row=2, sticky="ew")
        ttk.Label(primary, text="01  选择素材     →     02  勾选交付内容     →     03  开始处理", style="Section.TLabel").pack(anchor="w")
        ttk.Label(primary, text="已有视频？从单作品交付开始。多个剧集目录可使用批量交付。", style="Muted.TLabel").pack(anchor="w", pady=(12, 18))
        actions = ttk.Frame(primary, style="Card.TFrame")
        actions.pack(anchor="w")
        ttk.Button(actions, text="单作品交付", style="Accent.TButton", command=lambda: navigate("single")).pack(side="left")
        ttk.Button(actions, text="批量交付", command=lambda: navigate("batch")).pack(side="left", padx=10)
        ttk.Button(actions, text="扫描素材", command=lambda: navigate("source")).pack(side="left")
        tools = ttk.Frame(self)
        tools.grid(row=3, sticky="ew", pady=16)
        tools.columnconfigure((0, 1), weight=1, uniform="home")
        for col, title, description, button, target in (
            (0, "AI 与模型", "生成新剧名、简介、分镜描述和主题海报。\n个人 API Key 优先；内置模型需卡密开通权限。", "设置 AI 模型", "ai"),
            (1, "独立创作工具", "用 FableCut 编辑多轨视频，或从主题生成分镜。\n视频工程图请在交付内容中勾选生成。", "打开多轨剪辑", "fablecut"),
        ):
            card = ttk.Frame(tools, style="Card.TFrame", padding=20)
            card.grid(row=0, column=col, sticky="nsew", padx=(0, 7) if col == 0 else (7, 0))
            ttk.Label(card, text=title, style="Section.TLabel").pack(anchor="w")
            ttk.Label(card, text=description, style="Muted.TLabel", wraplength=330, justify="left").pack(anchor="w", pady=(10, 18))
            ttk.Button(card, text=button, command=lambda key=target: navigate(key)).pack(anchor="w")
        hint = ttk.Frame(self, style="Card.TFrame", padding=20)
        hint.grid(row=4, sticky="ew")
        ttk.Label(hint, text="交付小贴士", style="Section.TLabel").pack(anchor="w")
        ttk.Label(hint, text="• 视频与报告、海报、工程图可并行生成，按所需勾选即可。\n• 红色日志表示失败或不可用；处理结束后可点“修复”仅重试失败步骤。\n• 更换安装版本会保留机器码、激活状态与个人配置。", style="Muted.TLabel", justify="left", wraplength=740).pack(anchor="w", pady=(10, 0))
        self.rowconfigure(5, weight=1)
        ttk.Label(self, text=f"{APP_NAME} {APP_VERSION}  ·  {DISCLAIMER}", foreground=theme.MUTED, font=theme.FONT_SMALL, wraplength=760).grid(row=6, sticky="w", pady=(16, 0))

"""Main window shell: dark sidebar with grouped navigation on the left, the
selected page on the right. Pages are built lazily on first visit so
startup doesn't pay for tabs the user never opens."""
import tkinter as tk
from tkinter import ttk

from ..branding import APP_NAME
from ..ai_storyboard import config as ai_config
from ..license import gate
from . import theme
from .ai_config_dialog import PROVIDERS, run_config_dialog
from .ai_storyboard_panel import AIStoryboardFrame
from .cost_report_panel import CostReportFrame
from .fixed_slice_panel import FixedSlicePanel
from .fablecut_panel import FableCutPanel
from .source_scan_panel import SourceScanPanel
from .work_panel import WorkPanel


class AIConfigPage(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=(28, 22))
        self.status_var = tk.StringVar()
        ttk.Label(self, text="AI 配置", style="Title.TLabel").pack(anchor="w", pady=(0, 14))
        card = ttk.Frame(self, style="Card.TFrame", padding=18)
        card.pack(fill="x")
        ttk.Label(card, text="AI 接口", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            card,
            text="文字和图片可分别配置个人 API Key，优先使用个人账号；留空使用后台内置模型。个人 Key 仅发送到对应服务商。",
            style="Muted.TLabel", wraplength=640, justify="left",
        ).pack(anchor="w", pady=(4, 12))
        ttk.Label(card, textvariable=self.status_var, style="Card.TLabel").pack(anchor="w", pady=(0, 12))
        ttk.Button(card, text="打开配置…", style="Accent.TButton", command=self.configure_ai).pack(anchor="w")
        self.refresh()

    def refresh(self):
        cfg = ai_config.load()
        settings = ai_config.settings(cfg)
        labels = []
        from ..ai_storyboard.routing import _profile, image_settings
        for kind, label in (("text", "文字"), ("image", "海报"), ("vision", "分镜视觉")):
            provider, profile = _profile(settings, kind)
            key = image_settings(settings)[0] if kind == "image" else profile.get("api_key", "")
            labels.append(f"{label}：{PROVIDERS.get(provider, provider)}（个人）" if key else f"{label}：后台内置")
        self.status_var.set("；".join(labels))

    def configure_ai(self):
        run_config_dialog(self)
        self.refresh()


def _plain(factory):
    """Wrap an existing panel (built for the old tab layout, padding only)
    under a page title so it matches the other pages."""
    def build(parent, title):
        page = ttk.Frame(parent, padding=(28, 22))
        ttk.Label(page, text=title, style="Title.TLabel").pack(anchor="w", pady=(0, 14))
        card = ttk.Frame(page, style="Card.TFrame")
        card.pack(fill="both", expand=True)
        factory(card).pack(fill="both", expand=True)
        return page
    return build


def _ocr_rename(parent):
    from ..main import MainWindow  # deferred: main imports this module
    return MainWindow(parent)


class Shell(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.pack(fill="both", expand=True)
        self._pages: dict = {}
        self._nav: dict = {}
        self._current = None

        self.groups = [
            ("工作空间", [
                ("source", "源内容扫描", lambda p: SourceScanPanel(p, self._use_source_selection, self._slice_source_selection)),
                ("single", "单个作品", lambda p: WorkPanel(p, batch=False)),
                ("batch", "批量处理", lambda p: WorkPanel(p, batch=True)),
            ]),
            ("独立生成", [
                ("fablecut", "多轨视频剪辑", lambda p: FableCutPanel(p)),
                ("storyboard", "AI 分镜工程图", lambda p: _plain(AIStoryboardFrame)(p, "AI 分镜工程图")),
                ("fixed_slice", "固定时长切片", lambda p: FixedSlicePanel(p)),
            ]),
            ("配置与工具", [
                ("ai", "AI 配置", lambda p: AIConfigPage(p)),
                ("cost", "成本报表", lambda p: _plain(CostReportFrame)(p, "成本报表")),
                ("rename", "OCR 批量改名", lambda p: _plain(_ocr_rename)(p, "OCR 批量改名")),
            ]),
        ]
        self._factories = {key: f for _g, items in self.groups for key, _l, f in items}

        self._build_sidebar()
        self.content = ttk.Frame(self)
        self.content.pack(side="left", fill="both", expand=True)
        self.show("single")

    def _use_source_selection(self, root, series, output):
        self.show("batch")
        self._pages["batch"].set_source_selection(root, [item.folder for item in series], output)

    def _slice_source_selection(self, series, output):
        self.show("fixed_slice")
        self._pages["fixed_slice"].set_files(
            [video for item in series for video in item.videos], output)

    def _build_sidebar(self):
        bar = tk.Frame(self, bg=theme.SIDEBAR, width=230)
        bar.pack(side="left", fill="y")
        bar.pack_propagate(False)

        brand = tk.Frame(bar, bg=theme.SIDEBAR)
        brand.pack(fill="x", padx=20, pady=(26, 18))
        tk.Label(brand, text=" V ", bg=theme.ACCENT, fg="white", font=(theme.FONT_FAMILY, 14, "bold")).pack(side="left")
        tk.Label(brand, text=APP_NAME, bg=theme.SIDEBAR, fg="white", font=(theme.FONT_FAMILY, 13, "bold")).pack(side="left", padx=10)

        for title, items in self.groups:
            tk.Label(bar, text=title, bg=theme.SIDEBAR, fg=theme.SIDEBAR_MUTED, font=theme.FONT_SMALL, anchor="w").pack(
                fill="x", padx=22, pady=(14, 4)
            )
            for key, label, _f in items:
                lbl = tk.Label(
                    bar, text=label, bg=theme.SIDEBAR, fg=theme.SIDEBAR_TEXT, font=theme.FONT,
                    anchor="w", padx=18, pady=9, cursor="hand2",
                )
                lbl.pack(fill="x", padx=10, pady=1)
                lbl.bind("<Button-1>", lambda _e, k=key: self.show(k))
                lbl.bind("<Enter>", lambda _e, k=key: self._paint(k, hover=True))
                lbl.bind("<Leave>", lambda _e, k=key: self._paint(k, hover=False))
                self._nav[key] = lbl

        tk.Label(
            bar, text=gate.expiry_text(), bg=theme.SIDEBAR, fg=theme.SIDEBAR_MUTED,
            font=theme.FONT_SMALL, anchor="w", wraplength=190, justify="left",
        ).pack(side="bottom", fill="x", padx=22, pady=18)

    def _paint(self, key, hover):
        if key == self._current:
            return
        self._nav[key].configure(bg=theme.SIDEBAR_HOVER if hover else theme.SIDEBAR)

    def show(self, key):
        if self._current:
            self._pages[self._current].pack_forget()
            self._nav[self._current].configure(bg=theme.SIDEBAR, fg=theme.SIDEBAR_TEXT)
        if key not in self._pages:
            self._pages[key] = self._factories[key](self.content)
        self._pages[key].pack(fill="both", expand=True)
        self._nav[key].configure(bg=theme.SIDEBAR_ACTIVE, fg="white")
        self._current = key

    def shutdown(self):
        for page in self._pages.values():
            close = getattr(page, "shutdown", None)
            if close:
                close()

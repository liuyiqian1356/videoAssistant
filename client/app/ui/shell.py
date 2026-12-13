"""Main window shell: dark sidebar with grouped navigation on the left, the
selected page on the right. Pages are built lazily on first visit so
startup doesn't pay for tabs the user never opens."""
import tkinter as tk
import queue
import threading
from tkinter import ttk

from ..branding import APP_NAME, APP_VERSION
from ..ai_storyboard import config as ai_config
from ..license import gate
from . import theme
from .home import HomePage
from .ai_config_dialog import PROVIDERS, run_config_dialog
from .ai_storyboard_panel import AIStoryboardFrame
from .cost_report_panel import CostReportFrame
from .fixed_slice_panel import FixedSlicePanel
from .fablecut_panel import FableCutPanel
from .project_panel import ProjectPanel
from .source_scan_panel import SourceScanPanel
from .poster_panel import PosterPanel
from .highlight_panel import HighlightPanel
from .report_proof_panel import ReportProofPanel
from .work_panel import WorkPanel
from .workspace import ScrollPage, ToolWorkspace, bind_resize
from .task_center_panel import TaskCenterPanel
from .subtitle_panel import SubtitlePanel
from .rail_panel import RailPanel
from .reorder_panel import ReorderPanel
from .audio_separation_panel import AudioSeparationPanel


class AIConfigPage(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=(28, 22))
        self.status_var = tk.StringVar()
        self.access_var = tk.StringVar(value="内置 AI 由卡密授权，个人 Key 不受该权限限制。")
        self._closed = False
        self._access_queue = queue.Queue()
        self._access_timer = None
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
        ttk.Separator(card).pack(fill="x", pady=16)
        ttk.Label(card, textvariable=self.access_var, style="Muted.TLabel", wraplength=700).pack(anchor="w")
        self.check_btn = ttk.Button(card, text="检查内置 AI 权限", command=self.check_access)
        self.check_btn.pack(anchor="w", pady=(12, 0))
        self.refresh()

    def check_access(self):
        self.check_btn.configure(state="disabled")
        self.access_var.set("正在检查卡密权限与服务端模型…")
        def worker():
            from ..ai_storyboard.routing import server_models
            try:
                result = server_models(refresh=True)
                enabled = [label for key, label in (("text", "文字"), ("image", "图片"), ("vision", "分镜视觉")) if result.get(key, {}).get("enabled")]
                self._access_queue.put("内置 AI 已开通；服务端已启用：" + ("、".join(enabled) or "暂无，请联系管理员配置"))
            except Exception as exc:
                self._access_queue.put(str(exc))
        threading.Thread(target=worker, daemon=True, name="ai-access-check").start()
        self._access_timer = self.after(100, self._poll_access)

    def _poll_access(self):
        if self._closed:
            return
        try:
            self.access_var.set(self._access_queue.get_nowait())
            self.check_btn.configure(state="normal")
            self._access_timer = None
        except queue.Empty:
            self._access_timer = self.after(100, self._poll_access)

    def shutdown(self):
        self._closed = True
        if self._access_timer:
            self.after_cancel(self._access_timer)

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
        panel = factory(card)
        panel.pack(fill="both", expand=True)
        if hasattr(panel, "shutdown"):
            page.shutdown = panel.shutdown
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

        self._main_pages = {}
        self._viewports = []
        self.workspaces = {
            "deliver": [
                ("single", "单作品", lambda p: WorkPanel(p, batch=False)),
                ("batch", "批量作品", lambda p: WorkPanel(p, batch=True)),
                ("source", "扫描素材", lambda p: SourceScanPanel(p, self._use_source_selection, self._slice_source_selection)),
            ],
            "edit": [
                ("fablecut", "多轨剪辑", FableCutPanel),
                ("highlights", "高光与钩子", HighlightPanel),
                ("fixed_slice", "导出定长素材", FixedSlicePanel),
                ("reorder", "集序重排", ReorderPanel),
            ],
            "audio": [
                ("subtitles", "字幕校对与重烧", SubtitlePanel),
                ("audio_separation", "人声与伴奏", AudioSeparationPanel),
            ],
            "assets": [
                ("project", "分镜与资产", ProjectPanel),
                ("poster", "独立海报", PosterPanel),
                ("storyboard", "脚本创作", lambda p: _plain(AIStoryboardFrame)(p, "AI 脚本与分镜创作")),
                ("rails", "分轨长图", RailPanel),
            ],
            "report": [
                ("report_proof", "报审与证明", ReportProofPanel),
                ("cost", "成本记账", lambda p: _plain(CostReportFrame)(p, "成本记账")),
            ],
        }
        self._aliases = {key: group for group, items in self.workspaces.items() for key, _, _ in items}
        def workspace(key):
            return lambda parent: ToolWorkspace(parent, self.workspaces[key], self._register_tool)
        self.groups = [
            ("工作区", [
                ("home", "开始使用", lambda p: HomePage(p, self.show)),
                ("deliver", "处理与交付", workspace("deliver")),
                ("tasks", "项目与任务", lambda p: TaskCenterPanel(p, lambda:self.show("single"))),
            ]),
            ("创作工具", [
                ("edit", "剪辑与素材", workspace("edit")),
                ("audio", "字幕与声音", workspace("audio")),
                ("assets", "分镜与海报", workspace("assets")),
                ("report", "报审与成本", workspace("report")),
            ]),
            ("设置与辅助", [
                ("ai", "AI 模型配置", AIConfigPage),
                ("rename", "批量文件改名", lambda p: _plain(_ocr_rename)(p, "OCR 批量改名")),
            ]),
        ]
        self._factories = {key: f for _g, items in self.groups for key, _l, f in items}

        self._build_sidebar()
        self.content = ttk.Frame(self)
        self.content.pack(side="left", fill="both", expand=True)
        self.show("home")

    def _use_source_selection(self, root, series, output):
        self.show("batch")
        self._pages["batch"].set_source_selection(root, [item.folder for item in series], output)

    def _slice_source_selection(self, series, output):
        self.show("fixed_slice")
        self._pages["fixed_slice"].set_files(
            [video for item in series for video in item.videos], output)

    def _build_sidebar(self):
        bar = tk.Frame(self, bg=theme.SIDEBAR, width=210)
        bar.pack(side="left", fill="y")
        bar.pack_propagate(False)

        brand = tk.Frame(bar, bg=theme.SIDEBAR)
        brand.pack(fill="x", padx=20, pady=(18, 14))
        tk.Label(brand, text=" V ", bg=theme.ACCENT, fg="white", font=(theme.FONT_FAMILY, 14, "bold")).pack(side="left")
        tk.Label(brand, text=APP_NAME, bg=theme.SIDEBAR, fg="white", font=(theme.FONT_FAMILY, 13, "bold")).pack(side="left", padx=10)

        nav_host=tk.Frame(bar,bg=theme.SIDEBAR)
        nav_host.pack(fill='both',expand=True)
        nav_canvas=tk.Canvas(nav_host,bg=theme.SIDEBAR,highlightthickness=0,width=210)
        nav_scroll=ttk.Scrollbar(nav_host,orient='vertical',command=nav_canvas.yview)
        nav_canvas.pack(side='left',fill='both',expand=True)
        nav_canvas.configure(yscrollcommand=nav_scroll.set)
        nav=tk.Frame(nav_canvas,bg=theme.SIDEBAR)
        window_id=nav_canvas.create_window((0,0),window=nav,anchor='nw')
        nav_geometry=None
        nav_scroll_visible=False
        def nav_layout(event=None):
            nonlocal nav_geometry,nav_scroll_visible
            geometry=(nav_canvas.winfo_width(),nav.winfo_reqheight())
            if geometry!=nav_geometry:
                nav_geometry=geometry
                nav_canvas.itemconfigure(window_id,width=geometry[0])
                nav_canvas.configure(scrollregion=(0,0,*geometry))
            visible=geometry[1]>nav_canvas.winfo_height()+2
            if visible!=nav_scroll_visible:
                nav_scroll_visible=visible
                if visible:nav_scroll.pack(side='right',fill='y',before=nav_canvas)
                else:nav_scroll.pack_forget();nav_canvas.yview_moveto(0)
        bind_resize(nav,nav_layout)
        bind_resize(nav_canvas,nav_layout)
        def wheel(event):
            delta=1 if getattr(event,'num',None)==5 else -1 if getattr(event,'num',None)==4 else -1 if event.delta>0 else 1
            nav_canvas.yview_scroll(delta,'units')
        for title, items in self.groups:
            tk.Label(nav, text=title, bg=theme.SIDEBAR, fg="#e2e8f0", font=theme.FONT_BOLD, anchor="w").pack(
                fill="x", padx=22, pady=(10, 3)
            )
            for key, label, _f in items:
                lbl = ttk.Button(nav, text=label, style="Nav.TButton", command=lambda k=key: self.show(k), cursor="hand2")
                lbl.pack(fill="x", padx=10, pady=1)
                self._nav[key] = lbl
                lbl.bind("<MouseWheel>",wheel);lbl.bind("<Button-4>",wheel);lbl.bind("<Button-5>",wheel)

        tk.Label(
            bar, text=f"版本 {APP_VERSION}\n{gate.expiry_text()}", bg=theme.SIDEBAR, fg=theme.SIDEBAR_MUTED,
            font=theme.FONT_SMALL, anchor="w", wraplength=165, justify="left",
        ).pack(side="bottom", fill="x", padx=22, pady=12)

    def _register_tool(self, key, page):
        # Preserve one instance and direct links from scan results / home / tasks.
        self._pages[key] = page

    def show(self, key):
        group = self._aliases.get(key, key)
        if group not in self._main_pages:
            if group in self.workspaces:
                page = self._factories[group](self.content)
            else:
                viewport = ScrollPage(self.content)
                page = self._factories[group](viewport.body)
                page.pack(fill="both", expand=True)
                viewport.bind_content()
                self._viewports.append(viewport)
                self._pages[group] = page
                page = viewport
            self._main_pages[group] = page
        if self._current != group:
            if self._current:
                self._main_pages[self._current].pack_forget()
                self._nav[self._current].configure(style="Nav.TButton")
            self._main_pages[group].pack(fill="both", expand=True)
            self._nav[group].configure(style="Selected.Nav.TButton")
            self._current = group
        if key in self._aliases:
            self._main_pages[group].select(key)

    def shutdown(self):
        # Workspace owns its children; standalone viewport owns only geometry.
        for key, view in self._main_pages.items():
            page = view if key in self.workspaces else self._pages[key]
            close = getattr(page, "shutdown", None)
            if close: close()
        for viewport in self._viewports: viewport.shutdown()

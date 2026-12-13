"""Sidebar-style AI configuration with independent capability routing."""
import copy
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from ..ai_storyboard import config
from ..ai_storyboard.providers import ProviderError, validate_base_url, list_models, model_choices, validate_model_identifier, valid_model_identifier
from ..ai_storyboard import routing
from ..ai_storyboard import model_catalog
from . import theme

PROVIDERS = {"deepseek": "DeepSeek", "volcengine": "火山方舟", "openai": "OpenAI / ChatGPT", "minimax": "MiniMax"}
CHOICES = {"builtin": "后台内置", **PROVIDERS}


class AIConfigDialog(ttk.Frame):
    def __init__(self, window, data):
        super().__init__(window, padding=16)
        self.pack(fill="both", expand=True)
        style = ttk.Style(self)
        style.configure("AIConfig.TFrame", background=theme.CARD, borderwidth=0, relief="flat")
        # These are form containers, not nested cards. Inheriting Card.TFrame
        # draws borders through the gaps between form rows and around actions.
        style.layout("AIConfig.TFrame", [])
        for name, background, foreground in (
            ("AIConfig.TButton", theme.FIELD, theme.TEXT),
            ("AIConfigSave.TButton", theme.ACCENT, "#ffffff"),
            ("AIConfigNav.TButton", theme.BG, theme.TEXT),
        ):
            style.configure(name, background=background, foreground=foreground,
                            borderwidth=0, relief="flat", padding=(12, 8), font=theme.FONT)
            style.layout(name, [("Button.padding", {"sticky": "nswe", "children": [
                ("Button.label", {"sticky": "nswe"}),
            ]})])
        style.map("AIConfig.TButton", background=[("pressed", theme.BORDER),
                  ("active", "#e3e9f5"), ("focus", "#e3e9f5")])
        style.map("AIConfigSave.TButton", background=[("pressed", theme.ACCENT_HOVER),
                  ("active", theme.ACCENT_HOVER), ("focus", theme.ACCENT_HOVER)])
        style.map("AIConfigSave.TButton", foreground=[("disabled", theme.MUTED), ("!disabled", "#ffffff")])
        self.data = config.settings(data)
        self.provider_labels={k:v for k,v in PROVIDERS.items() if k!='openai' or
            (self.data['providers'][k].get('api_key','').strip() or self.data['providers'][k].get('image_api_key','').strip()) or
            self.data['providers'][k].get('base_url')!='https://api.openai.com/v1'}
        self.available_choices={'builtin':'后台内置',**self.provider_labels}
        self.saved = False
        self.events = queue.Queue()
        self.model_widgets = {}
        self.custom_model_widgets = {}
        self.model_status = {}
        self.model_requests = {}
        self.model_loaded = {}
        self.status = tk.StringVar(value="个人 Key 优先；对应 Key 留空时使用后台内置模型。")
        self.selections = {
            kind: tk.StringVar(value=self.available_choices.get(self.data.get(f"{kind}_provider"), "后台内置"))
            for kind in ("text", "image", "vision")
        }
        self.profiles = {}
        for provider, profile in self.data["providers"].items():
            self.profiles[provider] = {}
            for key, value in profile.items():
                variable = tk.BooleanVar(value=value) if isinstance(value, bool) else tk.StringVar(value=str(value))
                self.profiles[provider][key] = variable
            self.profiles[provider].setdefault("image_api_key", tk.StringVar(value=""))

        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)
        ttk.Label(self, text="AI 服务配置", style="Title.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 14))
        sidebar = tk.Frame(self, bg=theme.BG, width=172)
        sidebar.grid(row=1, column=0, sticky="ns")
        sidebar.grid_propagate(False)
        container = ttk.Frame(self)
        container.grid(row=1, column=1, sticky="nsew", padx=(14, 0))
        container.columnconfigure(0, weight=1)
        container.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(container, bg=theme.CARD, highlightthickness=0, borderwidth=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=self.canvas.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scrollbar.set)
        content = ttk.Frame(self.canvas, style="AIConfig.TFrame", padding=20)
        content.columnconfigure(0, weight=1)
        item = self.canvas.create_window(0, 0, anchor="nw", window=content)
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(item, width=event.width))
        content.bind("<Configure>", lambda _event: self.canvas.configure(scrollregion=self.canvas.bbox("all")))

        def scroll(event):
            widget = self.winfo_containing(event.x_root, event.y_root)
            if widget is not None and str(widget).startswith(str(self.canvas)):
                delta = -int(event.delta / 120) if abs(event.delta) >= 120 else -event.delta
                self.canvas.yview_scroll(delta, "units")

        window.bind("<MouseWheel>", scroll, add=True)
        self.pages = {"models": self._models_page(content)}
        for provider in self.provider_labels:
            self.pages[provider] = self._provider_page(content, provider)
        style = ttk.Style(self)
        style.configure(
            "AIConfigNav.TButton", background=theme.BG, foreground="#475569",
            bordercolor=theme.BG, lightcolor=theme.BG, darkcolor=theme.BG,
            relief="flat", borderwidth=0, anchor="w", padding=(14, 13), font=theme.FONT,
        )
        style.map(
            "AIConfigNav.TButton",
            background=[("selected", "#dbeafe"), ("pressed", "#dbeafe"),
                        ("active", "#e7eef8"), ("focus", "#e7eef8"), ("!disabled", theme.BG)],
            foreground=[("disabled", theme.MUTED), ("selected", "#1d4ed8"), ("!disabled", "#475569")],
        )
        self.nav = {}
        for row, (key, label) in enumerate([("models", "模型选择"), *self.provider_labels.items()]):
            button = ttk.Button(
                sidebar, text=label, style="AIConfigNav.TButton",
                command=lambda key=key: self.show(key),
            )
            button.grid(row=row, column=0, sticky="ew", padx=6, pady=3)
            self.nav[key] = button
        sidebar.columnconfigure(0, weight=1)
        footer = ttk.Frame(self)
        footer.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        footer.columnconfigure(0, weight=1)
        ttk.Label(footer, textvariable=self.status, wraplength=560).grid(row=0, column=0, sticky="w")
        ttk.Button(footer, text="保存配置", style="AIConfigSave.TButton", command=self.save).grid(row=0, column=1, padx=(12, 0))
        self.show("models")
        self.after(100, self._poll)

    def show(self, key):
        for name, page in self.pages.items():
            page.grid_remove()
            self.nav[name].state(["selected"] if name == key else ["!selected"])
        self.pages[key].grid(row=0, column=0, sticky="nsew")
        self.canvas.yview_moveto(0)
        if key in PROVIDERS:
            self.refresh_models(key, automatic=True)

    def _models_page(self, parent):
        page = ttk.Frame(parent, style="AIConfig.TFrame")
        page.columnconfigure(1, weight=1)
        ttk.Label(page, text="模型选择", style="Section.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 18))
        for row, (kind, label) in enumerate((
            ("text", "文字生成服务"), ("image", "海报生成模型"), ("vision", "分镜视觉模型"),
        ), start=1):
            options = self.available_choices if kind != "image" else {k:v for k,v in self.available_choices.items() if k!="deepseek"}
            ttk.Label(page, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 18), pady=10)
            ttk.Combobox(page, values=list(options.values()), textvariable=self.selections[kind],
                         state="readonly", width=30).grid(row=row, column=1, sticky="ew", pady=10)
        prompt_box = tk.Frame(page, bg="#eef4ff", padx=14, pady=12,
                              highlightbackground="#bfd1f3", highlightthickness=1)
        prompt_box.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(20, 0))
        tk.Label(prompt_box, text="海报提示词补充（优先于默认画面要求）", bg="#eef4ff", fg=theme.TEXT,
                 font=theme.FONT_BOLD, anchor="w").pack(fill="x", pady=(0, 8))
        self.poster_prompt = tk.Text(
            prompt_box, height=4, wrap="word", font=theme.FONT, bg="#ffffff", fg=theme.TEXT,
            insertbackground=theme.TEXT, selectbackground="#dce6fa", selectforeground=theme.TEXT,
            relief="solid", bd=1, highlightthickness=2, highlightbackground="#bfd1f3",
            highlightcolor=theme.ACCENT, padx=10, pady=8,
        )
        self.poster_prompt.pack(fill="x")
        self.poster_prompt.insert("1.0", self.data.get("poster_prompt", ""))
        tk.Label(prompt_box,
                 text="例如：突出女主角和关键道具，采用暖金色电影光影。保存后用于交付海报和独立海报生成。",
                 bg="#eef4ff", fg=theme.MUTED, font=theme.FONT_SMALL,
                 wraplength=560, justify="left", anchor="w").pack(fill="x", pady=(8, 0))
        ttk.Label(
            page, text="个人 Key 优先；未填写个人 Key 时，调用后台已启用的对应模型。\n仅在客户端选择 MiniMax 或保存后台 MiniMax Key，不会自动启用后台海报生成。管理员还需配置海报模型、开启该功能，并确保图片额度可用。",
            style="Muted.TLabel", wraplength=470, justify="left",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=22)
        return page

    def _provider_page(self, parent, provider):
        page = ttk.Frame(parent, style="AIConfig.TFrame")
        page.columnconfigure(1, weight=1)
        variables = self.profiles[provider]
        ttk.Label(page, text=PROVIDERS[provider], style="Section.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))
        ttk.Label(page, text="API Key", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=6)
        key_entry = ttk.Entry(page, textvariable=variables["api_key"], show="•", width=32)
        key_entry.grid(row=1, column=1, sticky="ew", pady=6)
        key_entry.bind("<FocusOut>", lambda _event: self.refresh_models(provider, automatic=True))
        key_entry.bind("<Return>", lambda _event: self.refresh_models(provider))
        fetch = ttk.Frame(page, style="AIConfig.TFrame")
        fetch.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 12))
        ttk.Button(fetch, text="刷新模型列表", style="AIConfig.TButton",
                   command=lambda: self.refresh_models(provider)).pack(side="left")
        self.model_status[provider] = tk.StringVar(value=self._bundled_status())
        ttk.Label(page, textvariable=self.model_status[provider], style="Muted.TLabel",
                  wraplength=500).grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 8))
        fields = [("文字模型", "model", "text")]
        if provider != "deepseek":
            fields += [("海报模型", "image_model", "image")]
        if provider in ("volcengine", "openai", "minimax", "deepseek"):
            fields += [("分镜视觉模型", "vision_model", "vision")]
        self.model_widgets[provider] = {}
        self.custom_model_widgets[provider] = {}
        for row, (label, key, kind) in enumerate(fields, start=4):
            ttk.Label(page, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 14), pady=4)
            saved = variables[key].get().strip()
            choices = model_catalog.merge_choices(provider, kind, [], saved, base_url=variables["base_url"].get())
            if (not saved or saved in model_catalog.UNAVAILABLE_MODELS) and choices:
                variables[key].set(choices[0])
            widget = ttk.Combobox(page, textvariable=variables[key], values=choices, state="readonly", width=30)
            widget.grid(row=row, column=1, sticky="ew", pady=4)
            self.model_widgets[provider][kind] = widget
        row = len(fields) + 4
        buttons = ttk.Frame(page, style="AIConfig.TFrame")
        buttons.grid(row=row, column=0, columnspan=2, sticky="w", pady=(12, 8))
        for kind, label in (("text", "测试文字"), ("vision", "测试视觉"), ("image", "测试海报")):
            if provider == "deepseek" and kind == "image":
                continue
            ttk.Button(buttons, text=label, style="AIConfig.TButton",
                       command=lambda kind=kind: self.test(provider, kind)).pack(side="left", padx=(0, 8))
        ttk.Label(page, text="一个 Key 默认用于该服务商的所有模型，留空则使用后台内置。\n测试会发起真实请求，图片测试会消耗图片额度。",
                  style="Muted.TLabel", wraplength=510).grid(row=row + 1, column=0, columnspan=2, sticky="w", pady=6)
        advanced = ttk.Frame(page, style="AIConfig.TFrame")
        advanced.columnconfigure(1, weight=1)
        toggle = ttk.Button(page, text="展开高级设置", style="AIConfig.TButton")
        toggle.grid(row=row + 2, column=0, columnspan=2, sticky="w", pady=(14, 4))

        def toggle_advanced():
            if advanced.winfo_manager():
                advanced.grid_remove()
                toggle.configure(text="展开高级设置")
            else:
                advanced.grid(row=row + 3, column=0, columnspan=2, sticky="ew", pady=8)
                toggle.configure(text="收起高级设置")
        toggle.configure(command=toggle_advanced)
        custom = [("自定义接口地址", "base_url", False)]
        if provider == "openai":
            custom.append(("接口格式", "protocol", False))
        if provider != "deepseek":
            custom.append(("独立图片 Key（可选）", "image_api_key", True))
        custom += [(label + "（全部／自定义）", key, False) for label, key, _kind in fields]
        if provider == "openai":
            custom.append(("海报 Responses 主模型（可选）", "poster_response_model", False))
        for index, (label, key, secret) in enumerate(custom):
            ttk.Label(advanced, text=label, style="Card.TLabel").grid(row=index, column=0, sticky="w", padx=(0, 12), pady=4)
            if key == "protocol":
                widget = ttk.Combobox(advanced, values=("responses", "chat"), textvariable=variables[key], state="readonly", width=26)
            elif key in ("model", "image_model", "vision_model"):
                saved = variables[key].get().strip()
                choices = model_catalog.bundled_choices(provider, {"model":"text","image_model":"image","vision_model":"vision"}[key])
                widget = ttk.Combobox(advanced, textvariable=variables[key], values=choices, width=26)
                kind = {"model": "text", "image_model": "image", "vision_model": "vision"}[key]
                self.custom_model_widgets[provider][kind] = widget
            else:
                widget = ttk.Entry(advanced, textvariable=variables[key], show="•" if secret else "", width=26)
            widget.grid(row=index, column=1, sticky="ew", pady=4)
            if key in ("base_url", "image_api_key"):
                widget.bind("<FocusOut>", lambda _event: self.refresh_models(provider, automatic=True))
        ttk.Label(advanced, text="仅在使用代理、独立图片 Key 或未列出的模型／Endpoint 时修改。\n超时、重试次数和分析并发由程序自动管理。",
                  style="Muted.TLabel", wraplength=500).grid(row=len(custom), column=0, columnspan=2, sticky="w", pady=8)
        invalid = [variables[key].get().strip() for _label, key, _kind in fields
                   if variables[key].get().strip() and not valid_model_identifier(provider, variables[key].get().strip(), variables["base_url"].get())]
        if invalid:
            self.model_status[provider].set("当前保存的“" + invalid[0][:40] + "”不是有效 Model ID，请重新选择；Key 已保留。")
        return page

    @staticmethod
    def _bundled_status():
        return f"国内模型参考列表更新于 {model_catalog.UPDATED_AT}。填写Key后只展示接口当前提供、状态正常且用途匹配的模型；是否有调用额度需测试确认。"

    def _model_signature(self, provider):
        variables = self.profiles[provider]
        return tuple(variables[key].get().strip() for key in ("base_url", "api_key", "image_api_key"))

    def refresh_models(self, provider, automatic=False):
        signature = self._model_signature(provider)
        base, key, image_key = signature
        if not key and not image_key:
            self.model_loaded.pop(provider,None)
            for kind,widget in self.model_widgets[provider].items():
                widget.configure(values=model_catalog.bundled_choices(provider,kind))
                self.custom_model_widgets[provider][kind].configure(values=model_catalog.bundled_choices(provider,kind))
            self.model_status[provider].set(self._bundled_status())
            return
        if automatic and self.model_loaded.get(provider) == signature:
            return
        pending = self.model_requests.get(provider)
        if pending and pending[1] == signature:
            return
        try:
            validate_base_url(base)
        except ProviderError as exc:
            self.model_status[provider].set(str(exc))
            return
        request_id = object()
        self.model_requests[provider] = (request_id, signature)
        self.model_status[provider].set("正在读取账号当前模型与状态，已下线和停用的模型将隐藏…")

        def worker():
            results, errors = {}, []
            catalogs = {}
            for kind in self.model_widgets[provider]:
                credential = (image_key or key) if kind == "image" else key
                if not credential:
                    continue
                if credential not in catalogs:
                    try:
                        catalogs[credential] = list_models(base, credential)
                    except Exception as exc:
                        catalogs[credential] = None
                        errors.append(str(exc))
                if catalogs[credential] is not None:
                    catalog = catalogs[credential]
                    results[kind] = (model_choices(catalog, kind), sorted({name for capability in ("text","vision","image") for name in model_choices(catalog,capability)}))
            self.events.put(("models", provider, request_id, signature, results, errors))
        threading.Thread(target=worker, daemon=True, name="ai-model-list").start()

    def _apply_models(self, provider, request_id, signature, results, errors):
        if self.model_requests.get(provider) != (request_id, signature):
            return
        self.model_requests.pop(provider, None)
        if self._model_signature(provider) != signature:
            return
        if not errors:
            self.model_loaded[provider] = signature
        for kind, (choices, all_models) in results.items():
            widget = self.model_widgets[provider][kind]
            current = widget.get().strip()
            widget.configure(values=model_catalog.merge_choices(provider, kind, choices, current, base_url=signature[0],authoritative=True))
            self.custom_model_widgets[provider][kind].configure(
                values=all_models)
            if current not in choices and not current.startswith('ep-'):
                preferred=model_catalog.DEFAULTS.get(provider,{}).get(kind)
                widget.set(preferred if preferred in choices else (choices[0] if choices else ''))
        missing = [dict(text="文字", image="海报", vision="视觉")[kind]
                   for kind, (choices, _all_models) in results.items() if not choices]
        if errors:
            for kind,widget in self.model_widgets[provider].items():
                if kind not in results:
                    widget.configure(values=[]);widget.set('');self.custom_model_widgets[provider][kind].configure(values=[])
            message = "账号列表刷新失败，无法确认当前可用模型；请检查Key／网络，或在高级设置手动配置Endpoint。" + errors[0]
        elif missing:
            message = "账号列表未识别到" + "、".join(missing) + "模型，已隐藏该用途的候选项；请确认Key权限或使用自定义Endpoint。"
        else:
            message = "已按账号接口更新：隐藏退役／停用模型及不支持当前用途的模型。可点击测试确认调用权限和额度。"
        invalid = [widget.get().strip() for widget in self.model_widgets[provider].values()
                   if widget.get().strip() and not valid_model_identifier(provider, widget.get().strip(), signature[0])]
        if invalid:
            message += " 当前保存的“" + invalid[0][:40] + "”不是有效 Model ID，请重新选择；Key 已保留。"
        self.model_status[provider].set(message)

    def values(self):
        result = copy.deepcopy(self.data)
        result["schema_version"] = 2
        result["poster_prompt"] = self.poster_prompt.get("1.0", "end-1c").strip()[:3000]
        for kind, var in self.selections.items():
            result[f"{kind}_provider"] = next(key for key, label in CHOICES.items() if label == var.get())
        try:
            result["vision_concurrency"] = 3
            for provider, fields in self.profiles.items():
                profile = result["providers"][provider]
                for key, var in fields.items():
                    value = var.get()
                    if key in ("timeout", "image_timeout", "vision_timeout", "download_timeout"):
                        value = int(value)
                        if not 5 <= value <= 600:
                            raise ValueError()
                    elif key == "attempts":
                        value = int(value)
                        if not 1 <= value <= 5:
                            raise ValueError()
                    elif isinstance(value, str):
                        value = value.strip()
                    profile[key] = value
                validate_base_url(profile["base_url"])
        except (ValueError, tk.TclError) as exc:
            raise ProviderError("模型配置格式有误，请检查高级设置") from exc
        for key in ("api_key", "model", "provider", "image_api_key", "image_model"):
            result.pop(key, None)
        return result

    def save(self):
        try:
            data = self.values()
            for kind in ("text", "image", "vision"):
                _provider, profile = routing._profile(data, kind)
                key = (profile.get("image_api_key", "") or profile.get("api_key", "")) if kind == "image" else profile.get("api_key", "")
                model = profile.get({"text": "model", "image": "image_model", "vision": "vision_model"}[kind], "")
                if key and model:
                    validate_model_identifier(_provider, model, profile["base_url"])
                if key and not model:
                    label = {"text": "文字", "image": "海报", "vision": "分镜视觉"}[kind]
                    raise ProviderError(f"请先在 {PROVIDERS[_provider]} 页面选择{label}模型")
            config.save(data)
        except (ProviderError, OSError) as exc:
            self.status.set(str(exc))
            return
        self.saved = True
        self.winfo_toplevel().destroy()

    def test(self, provider, kind):
        try:
            data = self.values()
            data[f"{kind}_provider"] = provider
            profile = data["providers"][provider]
            key = (profile.get("image_api_key") or profile["api_key"]) if kind == "image" else profile["api_key"]
            if not key:
                raise ProviderError("请先填写该服务的个人 API Key")
            image = None
            if kind == "vision":
                image = filedialog.askopenfilename(parent=self, title="选择测试图片", filetypes=[("图片", "*.png *.jpg *.jpeg *.webp")])
                if not image:
                    return
        except ProviderError as exc:
            self.status.set(str(exc))
            return
        signature=self._model_signature(provider)
        self.status.set(f"正在测试 {PROVIDERS[provider]}（个人 Key，模型：{profile[{'text':'model','image':'image_model','vision':'vision_model'}[kind]]}）…")

        def worker():
            try:
                from ..ai_storyboard.retry import generate_image, run_model_task, single_attempt
                report = lambda _channel, message: self.events.put(message)
                if kind == "image":
                    from PIL import Image
                    import io
                    payload = generate_image(routing.image_client(data), "一只陶瓷茶杯，简洁白色背景", log=report)
                    with Image.open(io.BytesIO(payload)) as result:
                        result.verify()
                elif kind == "vision":
                    client = single_attempt(routing.vision_client(data))
                    run_model_task(lambda: client.describe("简洁描述图片。", "用一句话描述主要内容", [Path(image)]),
                                   label="测试视觉", log=report, model_client=client,max_retries=0)
                else:
                    client = single_attempt(routing.chat_client(data))
                    run_model_task(lambda: client.complete("你是接口连通性测试助手。", "请回复连接成功"),
                                   label="测试文字", log=report, model_client=client,max_retries=0)
                model = profile[{"text":"model", "image":"image_model", "vision":"vision_model"}[kind]]
                self.events.put(f"测试成功（个人 Key · {PROVIDERS[provider]} · {model}）")
            except Exception as exc:
                model=profile[{"text":"model","image":"image_model","vision":"vision_model"}[kind]]
                self.events.put(('model-unavailable',provider,kind,model,signature,str(exc),getattr(exc,'retryable',True) is False))
        threading.Thread(target=worker, daemon=True, name="ai-config-test").start()

    def _poll(self):
        try:
            while True:
                event = self.events.get_nowait()
                if isinstance(event, tuple) and event[0] == "models":
                    self._apply_models(*event[1:])
                elif isinstance(event,tuple) and event[0]=='model-unavailable':
                    _,provider,kind,model,signature,reason,permanent=event
                    if self._model_signature(provider)!=signature:continue
                    if permanent:
                        widget=self.model_widgets[provider][kind]
                        widget.configure(values=[v for v in widget.cget('values') if v!=model])
                        custom=self.custom_model_widgets[provider][kind]
                        custom.configure(values=[v for v in custom.cget('values') if v!=model])
                        if widget.get()==model:widget.set('')
                        self.model_status[provider].set('该模型调用被拒绝，已从候选项隐藏；处理权限／额度后可刷新。')
                    self.status.set(reason)
                else:
                    self.status.set(event)
        except queue.Empty:
            pass
        self.after(100, self._poll)


def run_config_dialog(parent=None):
    win = tk.Toplevel(parent) if parent else tk.Tk()
    win.title("AI 服务配置")
    win.geometry("930x790")
    win.minsize(860, 740)
    if parent is None:
        theme.apply(win)
    else:
        win.configure(bg=theme.BG)
    dialog = AIConfigDialog(win, config.load())
    win.grab_set()
    win.mainloop() if parent is None else win.wait_window()
    return dialog.saved

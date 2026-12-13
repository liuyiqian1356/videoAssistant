"""Single / batch delivery with bounded settings tabs and persistent logs.

The pipeline runs in a worker thread; log lines cross back through a
queue.Queue drained on the Tk main thread via after() -- same pattern as
storyboard_panel.py.
"""
import datetime
import dataclasses
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import works
from ..delivery_repair import pending_count, Journal
from .. import task_center
from ..dedup.processor import VIDEO_MODES
from ..dedup import settings_store
from . import theme
from .workspace import ScrollPage, bind_resize
from .log_style import configure_log, log_tags
from .video_settings_dialog import edit_video_settings

ALL_WORKS = "全部作品"


class WorkPanel(ttk.Frame):
    def __init__(self, master, batch: bool = False):
        super().__init__(master, padding=(28, 22))
        self.batch = batch

        self.in_var = tk.StringVar()
        self.out_var = tk.StringVar()
        self._output_manual = False
        self.title_var = tk.StringVar()
        self.task_var = tk.StringVar(value=works.TASK_VIDEO)
        self.mode_var = tk.StringVar(value=works.MODE_SMART_DEDUP)
        self.model_var = tk.StringVar(value="small")
        self.found_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="就绪")
        self.filter_var = tk.StringVar(value=ALL_WORKS)
        self.report_var = tk.BooleanVar(value=False)
        self.cost_var = tk.BooleanVar(value=False)
        self.board_var = tk.BooleanVar(value=True)
        self.clips_var = tk.BooleanVar(value=False)
        self.poster_var = tk.BooleanVar(value=True)
        self.engineering_var = tk.BooleanVar(value=True)
        self.editor_capture_var = tk.BooleanVar(value=False)
        self.workbench_var = tk.BooleanVar(value=True)
        self.demo_video_var = tk.BooleanVar(value=False)
        self.assets_var = tk.BooleanVar(value=False)
        self.proof_var = tk.BooleanVar(value=False)
        self.rails_var = tk.BooleanVar(value=False)
        self.rail_transcript_var = tk.BooleanVar(value=False)
        self.merge_episodes_var = tk.BooleanVar(value=False)
        self.merge_group_size_var = tk.StringVar(value="2")
        self.video_settings = settings_store.load()
        initial_video_settings = self.video_settings.get(self.mode_var.get())
        self.full_series_var = tk.BooleanVar(value=bool(initial_video_settings and initial_video_settings.merge_full_series))
        self.long_segment_var = tk.StringVar(value=str(initial_video_settings.long_video_segment_minutes if initial_video_settings else 2))
        self.min_tail_var = tk.StringVar(value=str((initial_video_settings.long_video_min_tail_minutes or 2) if initial_video_settings else 2))
        self.cost_template_var = tk.StringVar(value="")
        self.mode_hint_var = tk.StringVar()
        self.selected_folders: list[Path] | None = None
        self.selected_root: Path | None = None

        self._log: list[tuple[str, str, str, str]] = []  # (time, work, channel, text)
        self._queue: queue.Queue = queue.Queue()
        self._running = False
        self._repair_paths = []
        self._stop = threading.Event()
        self._closed = False
        self._drain_job = None
        self._worker = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        ttk.Label(self, text="批量处理与交付" if batch else "视频处理与交付", style="Title.TLabel").grid(row=0,column=0,sticky='w',pady=(0,10))
        self.panes=ttk.Panedwindow(self,orient='vertical')
        self.panes.grid(row=1,column=0,sticky='nsew')
        settings=ttk.Frame(self.panes);self.panes.add(settings,weight=3)
        self.config_tabs=ttk.Notebook(settings);self.config_tabs.pack(fill='both',expand=True)
        self._settings_views=[]
        for key,label in (('source','素材与处理'),('delivery','交付内容'),('merge','合并与分段')):
            view=ScrollPage(self.config_tabs,height=300);self.config_tabs.add(view,text=label)
            self._settings_views.append(view);setattr(self,key+'_tab',view)
        top=self.source_tab.body;top.columnconfigure((0,1),weight=1,uniform='top')
        self.input_card=self._build_input_card(top)
        self.process_card=self._build_process_card(top)
        self._source_wide=None
        bind_resize(self.source_tab.canvas,self._reflow_source,add='+')
        self._reflow_source()
        self._build_delivery_options(self.delivery_tab.body)
        self._build_merge_options(self.merge_tab.body)
        for view in self._settings_views:view.bind_content()
        self.log_area=self._build_log_area();self.panes.add(self.log_area,weight=2)
        self._placed=False
        def initial_split(event):
            if not self._placed and event.height>150:
                self._placed=True;self.panes.sashpos(0,min(340,max(180,event.height-190)))
        bind_resize(self.panes,initial_split)
        self.task_var.trace_add("write", lambda *_: self._sync_task_type())
        self.mode_var.trace_add("write", lambda *_: self._sync_mode())
        self.cost_var.trace_add("write", lambda *_: self._sync_template_visibility())
        self.merge_episodes_var.trace_add("write", lambda *_: self._on_merge_option("group"))
        self.full_series_var.trace_add("write", lambda *_: self._on_merge_option("full"))

        bar = ttk.Frame(self)
        bar.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        self.run_btn = ttk.Button(bar, text="开始处理", style="Accent.TButton", command=self.start)
        self.run_btn.pack(side="left")
        self.stop_btn = ttk.Button(bar, text="停止", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0))
        style = ttk.Style(self)
        style.configure("Repair.TButton", foreground="#dc2626")
        style.map("Repair.TButton", foreground=[("active", "#b91c1c"), ("!disabled", "#dc2626")])
        self.repair_btn = ttk.Button(bar, text="修复", style="Repair.TButton", command=self.repair)
        self.progress_bar = ttk.Progressbar(bar, length=120, maximum=100)
        self.progress_bar.pack(side="right",padx=(8,0))
        ttk.Label(bar, textvariable=self.status_var, foreground=theme.MUTED).pack(
            side="left", fill="x", expand=True, padx=10)

        self.in_var.trace_add("write", lambda *_: (self._refresh_found(), self._find_repairs()))
        self.out_var.trace_add("write", lambda *_: self._find_repairs())
        self._sync_task_type()

    # ---- cards -----------------------------------------------------------------

    def _reflow_source(self,event=None):
        available=self.source_tab.canvas.winfo_width()
        wide=available>=790
        if hasattr(self,'process_hint'):
            wrap=max(180,(available//2-46) if wide else available-40)
            if int(self.process_hint.cget('wraplength'))!=wrap:self.process_hint.configure(wraplength=wrap)
        if wide==self._source_wide:return
        self._source_wide=wide
        self.input_card.grid(row=0,column=0,columnspan=1 if wide else 2,sticky='nsew',padx=(0,6) if wide else 0,pady=6)
        self.process_card.grid(row=0 if wide else 1,column=1 if wide else 0,columnspan=1 if wide else 2,sticky='nsew',padx=(6,0) if wide else 0,pady=6)

    def _card(self, parent, heading):
        card = ttk.Frame(parent, style="Card.TFrame", padding=18)
        ttk.Label(card, text=heading, style="Section.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        return card

    def _dir_row(self, card, row, label, var, command):
        ttk.Label(card, text=label, style="Card.TLabel").grid(row=row, column=0, columnspan=3, sticky="w", pady=(8, 3))
        ttk.Entry(card, textvariable=var).grid(row=row + 1, column=0, columnspan=2, sticky="ew")
        ttk.Button(card, text="选择目录", command=command).grid(row=row + 1, column=2, padx=(8, 0))

    def _build_input_card(self, parent):
        card = self._card(parent, "输入与输出")
        card.grid_columnconfigure(1, weight=1)
        self._dir_row(card, 1, "输入目录" if not self.batch else "输入根目录", self.in_var, self.choose_in)
        ttk.Label(card, textvariable=self.found_var, style="Muted.TLabel").grid(row=1, column=1, columnspan=2, sticky="e")
        self._dir_row(card, 3, "输出目录", self.out_var, self.choose_out)
        if self.batch:
            ttk.Label(
                card,
                text="根目录下每个含视频的子文件夹视为一个作品，作品标题取文件夹名。",
                style="Muted.TLabel",
                wraplength=220,
                justify="left",
            ).grid(row=5, column=0, columnspan=3, sticky="w", pady=(12, 0))
        else:
            ttk.Label(card, text="原作品名称", style="Card.TLabel").grid(row=5, column=0, columnspan=3, sticky="w", pady=(8, 3))
            ttk.Entry(card, textvariable=self.title_var).grid(row=6, column=0, columnspan=3, sticky="ew")
        return card

    def _build_process_card(self, parent):
        card = self._card(parent, "处理方式")
        card.grid_columnconfigure((0, 1), weight=1, uniform="controls")
        ttk.Label(card, text="任务类型", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=(4, 3))
        ttk.Combobox(card, textvariable=self.task_var, values=works.TASK_TYPES,
                     state="readonly", width=12).grid(row=2, column=0, sticky="ew", padx=(0, 12))
        self.mode_label = ttk.Label(card, text="分析方式", style="Card.TLabel")
        self.mode_label.grid(row=1, column=1, sticky="w", pady=(4, 3))
        self.mode_box = ttk.Combobox(card, textvariable=self.mode_var,
                                     values=works.TASK_MODES[works.TASK_VIDEO], state="readonly", width=18)
        self.mode_box.grid(row=2, column=1, sticky="ew")
        self.model_label = ttk.Label(card, text="转写模型（Whisper）", style="Card.TLabel")
        self.model_label.grid(row=3, column=0, sticky="w", pady=(8, 3))
        self.model_box = ttk.Combobox(card, textvariable=self.model_var,
                                      values=works.WHISPER_MODELS, state="readonly", width=12)
        self.model_box.grid(row=4, column=0, sticky="ew", padx=(0, 12))

        self.mode_hint_var.set('')
        hint=ttk.Label(card,textvariable=self.mode_hint_var,style='Muted.TLabel',wraplength=300,justify='left')
        self.process_hint=hint
        hint.grid(row=6,column=0,columnspan=2,sticky='ew',pady=(12,8))
        self.video_settings_btn=ttk.Button(card,text='画质与处理参数…',command=self.edit_video_settings)
        self.video_settings_btn.grid(row=7,column=0,sticky='w',pady=6)
        self.scheme_btn=ttk.Button(card,text='处理方案库…',command=self.edit_schemes)
        self.scheme_btn.grid(row=7,column=1,sticky='w',pady=6)
        return card

    def _build_delivery_options(self,parent):
        parent.columnconfigure((0,1,2),weight=1,uniform='delivery')
        self.delivery_label=ttk.Label(parent,text='按需勾选交付内容',foreground=theme.MUTED)
        self.delivery_label.grid(row=0,column=0,columnspan=3,sticky='w',pady=(4,6))
        self._delivery_checks=[]
        delivery_options = (
            ("分镜分析报告（Word）", "分镜分析报告", self.report_var),
            ("成本配置报告", "成本配置报告", self.cost_var),
            ("按分镜切片（mp4）", "按分镜切片", self.clips_var),
            ("AI 分镜脚本（需先配置 AI）", "AI 分镜脚本", self.board_var),
            ("交付海报（JPG）", "交付海报", self.poster_var),
            ("分镜工程图（网页＋PNG）", "分镜工程图", self.engineering_var),
            ("剪辑器截图（PNG）", "剪辑器截图", self.editor_capture_var),
            ("HTML工作台", "HTML工作台", self.workbench_var),
            ("资产库与独立设定图（AI）", "资产库与设定图", self.assets_var),
            ("结构化制作证明包（ZIP）", "结构化证明包", self.proof_var),
            ("分轨长图（镜头／波形／对白）", "分轨长图", self.rails_var),
            ("分轨含本地对白转写（较慢）", "分轨对白转写", self.rail_transcript_var),
            ("工程演示视频（MP4）", "工程演示视频（MP4）", self.demo_video_var),
        )
        groups={}
        for title,col,ids in (('展示与报审',0,(7,12,4,9)),('分镜与资产',1,(3,5,8,0)),('素材与成本',2,(2,6,10,1))):
            box=ttk.Frame(parent,style='Card.TFrame',padding=(10,8))
            ttk.Label(box,text=title,style='Section.TLabel').grid(row=0,column=0,columnspan=2,sticky='w',pady=(0,5))
            box.grid(row=1,column=col,sticky='nsew',padx=(0,6) if col<2 else 0,pady=0)
            for j,i in enumerate(ids):groups[i]=(box,j+1)
        groups[11]=groups[10]
        for i,(full,short,var) in enumerate(delivery_options):
            box,row=groups[i]
            text='含对白' if i==11 else short
            if i==2:text='固定时长素材（10秒）'
            check=ttk.Checkbutton(box,text=text,variable=var,style='Card.TCheckbutton')
            check.grid(row=row,column=1 if i==11 else 0,columnspan=1 if i in (10,11) else 2,sticky='w',pady=1,padx=(8 if i==11 else 0,0))
            self._delivery_checks.append(check)
        self.slice_check=self._delivery_checks[2];self.editor_capture_check=self._delivery_checks[6]
        self.cost_template_row=ttk.Frame(parent);self.cost_template_row.grid(row=2,column=0,columnspan=3,sticky='ew',pady=(6,0));self.cost_template_row.columnconfigure(0,weight=1)
        ttk.Entry(self.cost_template_row,textvariable=self.cost_template_var,state='readonly').grid(row=0,column=0,sticky='ew')
        ttk.Button(self.cost_template_row,text='选择成本模板',command=self.choose_cost_template).grid(row=0,column=1,padx=(8,0))
        ttk.Button(self.cost_template_row,text='模板库与校准…',command=self.edit_cost_templates).grid(row=0,column=2,padx=(8,0))
        def sync_rails(*_):
            if self.rail_transcript_var.get() and not self.rails_var.get():self.rails_var.set(True)
        def parent_rails(*_):
            if not self.rails_var.get():self.rail_transcript_var.set(False)
        self.rail_transcript_var.trace_add('write',sync_rails);self.rails_var.trace_add('write',parent_rails)

    def _build_merge_options(self,parent):
        parent.columnconfigure(0,weight=1)
        card=self._card(parent,'集数编排');card.grid(row=0,column=0,sticky='ew',pady=8)
        self.merge_frame = ttk.Frame(card, style="Card.TFrame")
        self.merge_frame.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        validate_number=(self.register(lambda value: value=="" or (value.isascii() and value.isdecimal() and len(value)<=3)), "%P")
        def number_entry(parent, variable):
            return ttk.Entry(parent,width=5,justify="center",textvariable=variable,
                             validate="key",validatecommand=validate_number)
        self.merge_group_frame = ttk.Frame(self.merge_frame, style="Card.TFrame")
        self.merge_group_frame.pack(fill="x",pady=(0,8))
        ttk.Checkbutton(self.merge_group_frame,text="按集数合并",variable=self.merge_episodes_var,
                        style="Card.TCheckbutton").pack(side="left")
        ttk.Label(self.merge_group_frame,text="每",style="Card.TLabel").pack(side="left",padx=(12,5))
        self.merge_group_box=number_entry(self.merge_group_frame,self.merge_group_size_var)
        self.merge_group_box.pack(side="left")
        ttk.Label(self.merge_group_frame,text="集合成 1 集",style="Card.TLabel").pack(side="left",padx=(5,0))
        self.full_series_frame=ttk.Frame(self.merge_frame,style="Card.TFrame")
        self.full_series_frame.pack(fill="x")
        self.full_series_check=ttk.Checkbutton(self.full_series_frame,text="整剧合并后分段",
                           variable=self.full_series_var,style="Card.TCheckbutton")
        self.full_series_check.pack(anchor="w")
        segment_fields=ttk.Frame(self.full_series_frame,style="Card.TFrame")
        segment_fields.pack(anchor="w",padx=(25,0),pady=(7,0))
        ttk.Label(segment_fields,text="每段时长",style="Card.TLabel").grid(row=0,column=0,sticky="w")
        self.long_segment_box=number_entry(segment_fields,self.long_segment_var)
        self.long_segment_box.grid(row=0,column=1,padx=(8,5))
        ttk.Label(segment_fields,text="分钟",style="Card.TLabel").grid(row=0,column=2)
        ttk.Label(segment_fields,text="末集下限",style="Card.TLabel").grid(row=0,column=3,padx=(20,0))
        self.min_tail_box=number_entry(segment_fields,self.min_tail_var)
        self.min_tail_box.grid(row=0,column=4,padx=(8,5))
        ttk.Label(segment_fields,text="分钟",style="Card.TLabel").grid(row=0,column=5)
        self.long_segment_box.bind("<FocusOut>",lambda _:self._sync_tail_bounds())
        ttk.Label(self.full_series_frame,text="末集不足下限时并入前集，最后一集可超过每段时长。",
                  style="Muted.TLabel",wraplength=440,justify="left").pack(anchor="w",padx=(25,0),pady=(7,0))
        ttk.Label(self.merge_frame,text="两种方式任选其一；每段2–180分钟，按集数合并支持2–99集。",
                  style="Muted.TLabel",wraplength=400,justify="left").pack(anchor="w",pady=(7,0))
        return card

    def _sync_task_type(self):
        task = self.task_var.get()
        modes = works.TASK_MODES[task]
        self.mode_box.configure(values=modes)
        self.mode_label.configure(text="分析方式" if task == works.TASK_ANALYSIS else "处理模式")
        if self.mode_var.get() not in modes:
            self.mode_var.set(works.MODE_SMART_DEDUP if task == works.TASK_VIDEO else modes[0])
        else:
            self._sync_mode()

    def _sync_mode(self):
        mode = self.mode_var.get()
        video_mode = mode in VIDEO_MODES
        show_delivery = self.task_var.get() in (works.TASK_ANALYSIS, works.TASK_VIDEO)
        for widget in (self.delivery_label, *(check for check in self._delivery_checks if check is not self.editor_capture_check)):
            widget.grid() if show_delivery else widget.grid_remove()
        self.editor_capture_check.grid() if video_mode else self.editor_capture_check.grid_remove()
        self.config_tabs.tab(self.delivery_tab,state='normal' if show_delivery else 'hidden')
        self.config_tabs.tab(self.merge_tab,state='normal' if video_mode else 'hidden')
        self.slice_check.configure(text='固定时长素材（10秒）' if video_mode else '按镜头导出素材')
        self._sync_merge_controls()
        self._sync_template_visibility()
        for widget in (self.model_label, self.model_box):
            widget.grid() if mode == works.MODE_WITH_TRANSCRIPT else widget.grid_remove()
        self.video_settings_btn.grid() if video_mode else self.video_settings_btn.grid_remove()
        self.scheme_btn.grid() if video_mode else self.scheme_btn.grid_remove()
        if video_mode:
            self.mode_hint_var.set("交付按最终集数生成。合并时会检测并去除重复片尾，支持慢放重复画面；素材默认每10秒一份。")
        elif mode == works.MODE_DUPLICATE_SCAN:
            self.mode_hint_var.set("报告区分文件完全相同与画面相似；画面相似不代表文件完全相同，源文件保留。")
        else:
            self.mode_hint_var.set("按勾选项生成分析与交付文件。")

    def _sync_merge_controls(self):
        show = self.task_var.get() == works.TASK_VIDEO and self.mode_var.get() in VIDEO_MODES
        if show:
            self.merge_frame.grid()
        else:
            self.merge_frame.grid_remove()
        self.merge_group_box.configure(state="normal" if show and self.merge_episodes_var.get() else "disabled")
        self.long_segment_box.configure(state="normal" if show and self.full_series_var.get() else "disabled")
        self.min_tail_box.configure(state="normal" if show and self.full_series_var.get() else "disabled")

    def _segment_values(self):
        active=self.task_var.get()==works.TASK_VIDEO and self.full_series_var.get()
        try:
            segment=int(self.long_segment_var.get())
            minimum=int(self.min_tail_var.get())
            if not 2<=segment<=180 or not 1<=minimum<=segment:raise ValueError()
            return segment,minimum
        except (ValueError,tk.TclError):
            if not active:return 2,2
            raise ValueError('每段时长请输入2～180的整数；末集下限请输入1至每段时长之间的整数')

    def _sync_tail_bounds(self):
        try:
            segment=int(self.long_segment_var.get())
            if 2<=segment<=180 and int(self.min_tail_var.get())>segment:self.min_tail_var.set(str(segment))
        except (ValueError,tk.TclError):pass

    def _on_merge_option(self, changed):
        if self.merge_episodes_var.get() and self.full_series_var.get():
            if changed == "full":
                self.merge_episodes_var.set(False)
            else:
                self.full_series_var.set(False)
        self._sync_merge_controls()

    def edit_video_settings(self):
        mode = self.mode_var.get()
        if mode not in VIDEO_MODES:
            return
        try:self._segment_values()
        except ValueError as error:
            messagebox.showwarning('检查分段参数',str(error),parent=self)
            return
        result = edit_video_settings(self, mode, self.video_settings.get(mode))
        if result is not None:
            result = dataclasses.replace(result, merge_full_series=self.full_series_var.get(),
                                          long_video_segment_minutes=self._segment_values()[0],
                                          long_video_min_tail_minutes=self._segment_values()[1])
            self.video_settings[mode] = result
            try:
                settings_store.save(self.video_settings)
            except OSError as exc:
                messagebox.showerror("保存失败", f"视频处理参数未能保存：{exc}")

    def choose_cost_template(self):
        path = filedialog.askopenfilename(
            title="选择成本配置报告模板", filetypes=[("Word 文档", "*.docx")]
        )
        if path:
            self.cost_template_var.set(path)

    def _capture_scheme(self):
        from .. import processing_schemes
        mode=self.mode_var.get()
        if mode not in VIDEO_MODES:raise ValueError('请先选择视频输出模式')
        segment,tail=self._segment_values()
        count=int(self.merge_group_size_var.get()) if self.merge_episodes_var.get() else 1
        if self.merge_episodes_var.get() and not 2<=count<=99:raise ValueError('按集数合并需为2～99集')
        settings=dataclasses.replace(self.video_settings.get(mode,works.PRESETS[mode]),
            merge_full_series=self.full_series_var.get(),long_video_segment_minutes=segment,long_video_min_tail_minutes=tail)
        options={key:getattr(self,attr).get() for key,attr in self._scheme_variables().items()}
        options.update(merge_episodes=count,whisper_model=self.model_var.get())
        return processing_schemes.validate(dict(schema=processing_schemes.SCHEMA,name='当前设置',mode=mode,settings=dataclasses.asdict(settings),options=options))

    def edit_cost_templates(self):
        from .template_dialog import manage_templates
        manage_templates(self,self.cost_template_var.set,self.cost_template_var.get())

    @staticmethod
    def _scheme_variables():
        return dict(deliver_report='report_var',deliver_cost='cost_var',deliver_storyboard='board_var',
            deliver_clips='clips_var',deliver_poster='poster_var',deliver_engineering='engineering_var',
            deliver_editor_capture='editor_capture_var',deliver_workbench='workbench_var',deliver_demo_video='demo_video_var',
            deliver_assets='assets_var',deliver_proof='proof_var',deliver_rails='rails_var',rail_transcript='rail_transcript_var')

    def _apply_scheme(self,value):
        from .. import processing_schemes
        value=processing_schemes.validate(value);mode=value['mode'];settings=works.VideoSettings(**value['settings'])
        updated=dict(self.video_settings);updated[mode]=settings;settings_store.save(updated)
        self.video_settings=updated;self.task_var.set(works.TASK_VIDEO);self.mode_var.set(mode)
        self.merge_episodes_var.set(False);self.full_series_var.set(False)
        self.long_segment_var.set(str(settings.long_video_segment_minutes));self.min_tail_var.set(str(settings.long_video_min_tail_minutes or 2))
        count=value['options'].get('merge_episodes',1);self.merge_group_size_var.set(str(count if count>1 else 2))
        self.merge_episodes_var.set(count>1);self.full_series_var.set(settings.merge_full_series)
        for key,attr in self._scheme_variables().items():
            if key in value['options']:getattr(self,attr).set(value['options'][key])
        if 'deliver_workbench' not in value['options']:
            self.workbench_var.set(value['options'].get('deliver_demo_video',False))
        self.model_var.set(value['options'].get('whisper_model','small'))
        self.status_var.set('已应用处理方案：'+value['name']);self._sync_mode()

    def edit_schemes(self):
        from .scheme_dialog import manage_schemes
        manage_schemes(self,self._capture_scheme,self._apply_scheme)

    def _sync_template_visibility(self):
        if self.task_var.get() in (works.TASK_ANALYSIS, works.TASK_VIDEO) and self.cost_var.get():
            self.cost_template_row.grid()
        else:
            self.cost_template_row.grid_remove()

    def _build_log_area(self):
        wrap = ttk.Frame(self, style="Card.TFrame", padding=14)
        wrap.grid_columnconfigure(0, weight=1, uniform="log")
        wrap.grid_columnconfigure(1, weight=1, uniform="log")
        wrap.grid_rowconfigure(2, weight=1)

        head = ttk.Frame(wrap, style="Card.TFrame")
        head.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(head, text="运行日志", style="Section.TLabel").pack(side="left")
        self.filter_box = ttk.Combobox(head, textvariable=self.filter_var, values=[ALL_WORKS], state="readonly", width=24)
        self.filter_box.pack(side="left", padx=10)
        self.filter_box.bind("<<ComboboxSelected>>", lambda _e: self._render_logs())
        ttk.Button(head, text="清空日志", command=self.clear_logs).pack(side="right")

        ttk.Label(wrap, text="主任务日志", style="Muted.TLabel").grid(row=1, column=0, sticky="w", pady=(10, 3))
        ttk.Label(wrap, text="交付任务日志", style="Muted.TLabel").grid(row=1, column=1, sticky="w", padx=(10, 0), pady=(10, 3))
        self.main_log = self._make_text(wrap, 0, (0, 5))
        self.delivery_log = self._make_text(wrap, 1, (5, 0))
        return wrap

    def _make_text(self, parent, col, padx):
        box = ttk.Frame(parent, style="Card.TFrame")
        box.grid(row=2, column=col, sticky="nsew", padx=padx)
        box.grid_columnconfigure(0, weight=1)
        box.grid_rowconfigure(0, weight=1)
        text = tk.Text(
            box, height=5, width=30, wrap="word", state="disabled", bg="#fafbfd", fg=theme.TEXT, relief="flat",
            font=(theme.FONT_FAMILY, 9), padx=8, pady=6, highlightthickness=1, highlightbackground=theme.BORDER,
        )
        configure_log(text)
        bar = ttk.Scrollbar(box, command=text.yview)
        text.configure(yscrollcommand=bar.set)
        text.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")
        return text

    # ---- actions ---------------------------------------------------------------

    def choose_in(self):
        d = filedialog.askdirectory(title="选择输入目录")
        if d:
            self.in_var.set(d)
            if not self.batch and not self.title_var.get().strip():
                self.title_var.set(Path(d).name)
            if not self._output_manual:
                # Single-work outputs sit beside the source work folder;
                # batch outputs sit beside each source series under its root.
                default_root = Path(d) if self.batch else Path(d).parent
                self.out_var.set(str(default_root))

    def choose_out(self):
        d = filedialog.askdirectory(title="选择输出目录")
        if d:
            self.out_var.set(d)
            self._output_manual = True

    def _refresh_found(self):
        folder = self.in_var.get().strip()
        if not folder or not Path(folder).is_dir():
            self.found_var.set("")
            return
        if self.batch:
            if self.selected_root != Path(folder):
                self.selected_folders = None
            if self.selected_folders is not None:
                self.found_var.set(f"已选择 {len(self.selected_folders)} 个作品")
            else:
                self.found_var.set(f"已识别 {len(works.find_works(Path(folder)))} 个作品")
        else:
            self.found_var.set(f"已识别 {len(works.list_videos(Path(folder)))} 个视频")

    def set_source_selection(self, root: Path, folders: list[Path], output: Path):
        self.selected_root = root
        self.selected_folders = list(folders)
        self.in_var.set(str(root))
        self.out_var.set(str(output))
        self._output_manual = False
        self._refresh_found()

    def start(self):
        if self._running:
            return
        in_dir, out_dir = self.in_var.get().strip(), self.out_var.get().strip()
        if not in_dir or not Path(in_dir).is_dir():
            messagebox.showwarning("提示", "请先选择有效的输入目录")
            return
        if not out_dir:
            messagebox.showwarning("提示", "请先选择输出目录")
            return
        if self.mode_var.get() not in VIDEO_MODES and self.mode_var.get() != works.MODE_DUPLICATE_SCAN and not (self.report_var.get() or self.cost_var.get() or self.board_var.get() or self.clips_var.get() or self.poster_var.get() or self.engineering_var.get() or self.rails_var.get()):
            messagebox.showwarning("提示", "请至少勾选一项交付内容")
            return

        try:
            merge_count = int(self.merge_group_size_var.get()) if self.merge_episodes_var.get() else 1
            if merge_count != 1 and not 2 <= merge_count <= 99:
                raise ValueError()
        except (ValueError, tk.TclError):
            messagebox.showwarning("提示", "每组合并集数需在 2～99 之间")
            return
        if self.merge_episodes_var.get() and self.full_series_var.get():
            messagebox.showwarning("提示", "合并集数和整部剧合并分段不能同时选择")
            return

        mode = self.mode_var.get()
        if self.task_var.get() == works.TASK_VIDEO and mode in VIDEO_MODES:
            try:
                segment_minutes,min_tail_minutes = self._segment_values()
                if not 2 <= segment_minutes <= 180 or not 1<=min_tail_minutes<=segment_minutes:
                    raise ValueError()
                base_settings = self.video_settings.get(mode, works.PRESETS.get(mode, works.PRESETS[works.MODE_SMART_DEDUP]))
                self.video_settings[mode] = dataclasses.replace(
                    base_settings,
                    merge_full_series=self.full_series_var.get(),
                    long_video_segment_minutes=segment_minutes,
                    long_video_min_tail_minutes=min_tail_minutes,
                )
                settings_store.save(self.video_settings)
            except (ValueError, tk.TclError):
                messagebox.showwarning("提示", "长剧分段时长需在2～180分钟之间，末集最低时长需在1分钟至每段时长之间")
                return
            except OSError as exc:
                messagebox.showerror("保存失败", f"合并设置未能保存：{exc}")
                return

        if self.batch:
            folders = self.selected_folders if self.selected_root == Path(in_dir) and self.selected_folders is not None else works.find_works(Path(in_dir))
            if not folders:
                messagebox.showwarning("提示", "输入目录下没有找到含视频的作品文件夹")
                return
            jobs = [(p, p.name) for p in folders]
        else:
            if not works.list_videos(Path(in_dir)):
                messagebox.showwarning("提示", "输入目录里没有识别到视频文件")
                return
            title = self.title_var.get().strip() or Path(in_dir).name
            jobs = [(Path(in_dir), title)]

        requests = [
            works.WorkRequest(
                input_dir=p, output_dir=Path(out_dir), title=t, mode=self.mode_var.get(),
                whisper_model=self.model_var.get(), deliver_report=self.report_var.get(),
                deliver_cost=self.cost_var.get(), deliver_storyboard=self.board_var.get(),
                deliver_clips=self.clips_var.get(),
                deliver_poster=self.poster_var.get(),
                deliver_engineering=self.engineering_var.get(),
                deliver_editor_capture=self.editor_capture_var.get(),
                deliver_demo_video=self.demo_video_var.get(),
                deliver_workbench=self.workbench_var.get(),
                deliver_assets=self.assets_var.get(),
                deliver_proof=self.proof_var.get(),
                deliver_rails=self.rails_var.get(), rail_transcript=self.rails_var.get() and self.rail_transcript_var.get(),
                cost_template_path=Path(self.cost_template_var.get()) if self.cost_template_var.get() else None,
                video_settings=dataclasses.replace(
                    self.video_settings.get(mode, works.PRESETS.get(mode, works.PRESETS[works.MODE_SMART_DEDUP])),
                    merge_full_series=self.full_series_var.get(),
                    long_video_segment_minutes=self._segment_values()[0],
                    long_video_min_tail_minutes=self._segment_values()[1]),
                merge_episodes=merge_count,
            )
            for p, t in jobs
        ]
        self.filter_box.configure(values=[ALL_WORKS] + [r.title for r in requests])

        self._running = True
        self._repair_paths = []
        self.repair_btn.pack_forget()
        self._stop.clear()
        self.run_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.progress_bar.configure(mode="determinate", value=0)
        self.status_var.set(f"正在准备 {len(requests)} 个作品…")

        def worker():
            total_ok = total_failed = 0
            if self.batch:
                try:
                    from .. import batch_queue
                    batch_id=batch_queue.enqueue(requests)
                    self._queue.put(('log',('', 'main', f'整批队列已保存：{len(requests)}个作品；中断后可在项目与任务中继续整批')))
                    total_ok,total_failed=batch_queue.run(batch_id,
                        lambda title,ch,msg:self._queue.put(('log',(title,ch,msg))),
                        self._stop.is_set,
                        progress=lambda stage,percent:self._queue.put(('progress',(stage,percent))),
                        on_journal=lambda path:self._queue.put(('journal',path)))
                except Exception as exc:
                    self._queue.put(('log',('', 'main', f'整批队列未完成 — {type(exc).__name__}：{exc}')))
                    total_failed=1
                self._queue.put(('done',(total_ok,total_failed)))
                return
            for index, req in enumerate(requests, start=1):
                if self._stop.is_set():
                    break

                def report_progress(stage, percent):
                    prefix = f"作品 {index}/{len(requests)} · " if self.batch else ""
                    self._queue.put(("progress", (prefix + stage, percent)))

                report_progress("正在准备", None)
                try:
                    ok, failed = task_center.run_work(
                        req,
                        lambda ch, msg, w=req.title: self._queue.put(("log", (w, ch, msg))),
                        self._stop.is_set,
                        progress=report_progress,
                        on_journal=lambda path: self._queue.put(("journal", path)),
                    )
                except Exception as exc:
                    self._queue.put(("log", (req.title, "main", f"任务失败 — {exc}")))
                    ok, failed = 0, len(works.list_videos(req.input_dir))
                total_ok += ok
                total_failed += failed
            self._queue.put(("done", (total_ok, total_failed)))

        self._worker = threading.Thread(target=worker, daemon=True)
        self._worker.start()
        self._drain_job = self.after(100, self._drain)

    def _find_repairs(self):
        if self._running or not self.out_var.get().strip():
            return
        paths = []
        for path in Path(self.out_var.get()).glob("*/.delivery-state.json"):
            try:
                source = Path(Journal(path).data["request"]["input_dir"])
                selected = Path(self.in_var.get()).resolve()
                if source == selected or (self.batch and source.parent == selected):
                    paths.append(Journal(path).path)
            except (OSError, ValueError, KeyError):
                continue
        self._repair_paths = list(dict.fromkeys(paths))
        self._sync_repair_button()

    def _sync_repair_button(self):
        count = pending_count(self._repair_paths)
        if count and not self._running:
            self.repair_btn.config(text=f"修复（{count}）")
            self.repair_btn.pack(side="left", after=self.stop_btn, padx=(8, 0))
        else:
            self.repair_btn.pack_forget()
        return count

    def repair(self):
        if self._running or not pending_count(self._repair_paths):
            return
        self.filter_var.set(ALL_WORKS)
        self._render_logs()
        paths = list(self._repair_paths)
        self._running = True
        self._stop.clear()
        self.run_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.repair_btn.pack_forget()
        self.status_var.set("正在修复失败步骤…")

        def worker():
            for path in paths:
                if self._stop.is_set(): break
                try:
                    title = Journal(path).data["request"]["title"]
                    task_center.repair_work(path,
                        lambda ch, msg, w=title: self._queue.put(("log", (w, ch, msg))),
                        self._stop.is_set,
                        lambda stage, percent: self._queue.put(("progress", (stage, percent))))
                except Exception as exc:
                    self._queue.put(("log", ("修复", "delivery", f"修复任务失败 — {exc}")))
            self._queue.put(("repair_done", None))
        self._worker = threading.Thread(target=worker, daemon=True)
        self._worker.start()
        self._drain_job = self.after(100, self._drain)

    def stop(self):
        self._stop.set()
        self.progress_bar.stop()
        self.status_var.set("正在停止…")

    def _drain(self):
        self._drain_job = None
        if self._closed:
            return
        pending={"main":[],"delivery":[]}
        try:
            deadline=time.monotonic()+0.012
            for _ in range(100):
                if time.monotonic()>=deadline:break
                kind, payload = self._queue.get_nowait()
                if kind == "log":
                    work, channel, msg = payload
                    self._log.append((datetime.datetime.now().strftime("%H:%M:%S"), work, channel, msg))
                    if self._visible(work):
                        pending['main' if channel=='main' else 'delivery'].append(self._log[-1])
                elif kind == "journal":
                    if payload not in self._repair_paths:
                        self._repair_paths.append(payload)
                elif kind == "repair_done":
                    self._running = False
                    self.run_btn.config(state="normal")
                    self.stop_btn.config(state="disabled")
                    self.progress_bar.stop()
                    remaining = self._sync_repair_button()
                    self.progress_bar.configure(mode="determinate", value=0 if remaining else 100)
                    self.status_var.set(f"修复结束：仍有 {remaining} 个失败步骤" if remaining else "全部失败步骤已修复，交付内容已补全")
                elif kind == "progress":
                    if self._stop.is_set():
                        continue
                    stage, percent = payload
                    if percent is None:
                        if str(self.progress_bar["mode"]) != "indeterminate":
                            self.progress_bar.configure(mode="indeterminate")
                            self.progress_bar.start(15)
                        self.status_var.set(f"{stage}…")
                    else:
                        self.progress_bar.stop()
                        self.progress_bar.configure(mode="determinate", value=percent)
                        self.status_var.set(f"{stage} · {percent}%")
                else:
                    ok, failed = payload
                    self._running = False
                    self.run_btn.config(state="normal")
                    self.stop_btn.config(state="disabled")
                    self.progress_bar.stop()
                    stopped = self._stop.is_set()
                    self.progress_bar.configure(mode="determinate", value=0 if stopped or failed else 100)
                    state = "已停止" if stopped else "结束"
                    self.status_var.set(f"{state}：视频成功 {ok}，失败 {failed}")
                    remaining = self._sync_repair_button()
                    if remaining:
                        self.status_var.set(self.status_var.get() + f" · 待修复 {remaining} 项")
        except queue.Empty:
            pass
        for channel,widget in (('main',self.main_log),('delivery',self.delivery_log)):
            self._write_batch(widget,pending[channel])
        if self._running or not self._queue.empty():
            self._drain_job = self.after(20 if not self._queue.empty() else 100, self._drain)

    # ---- log rendering ---------------------------------------------------------

    def _visible(self, work):
        return self.filter_var.get() in (ALL_WORKS, work)

    def _append_if_visible(self, work, channel, entry):
        if self._visible(work):
            self._write(self.main_log if channel == "main" else self.delivery_log, entry)

    def _write(self, widget, entry):
        self._write_batch(widget,[entry])

    def _write_batch(self,widget,entries):
        if not entries:return
        show_work=self.filter_var.get()==ALL_WORKS and self.batch
        chunks=[]
        for t,work,_ch,msg in entries:
            prefix=f'[{t}] '+(f'{work}：' if show_work else '')
            chunks.extend((prefix+msg+'\n',log_tags(msg)))
        # One Tcl insert and one scroll per batch avoids rewrapping/redrawing
        # the entire Windows text widget for every individual log message.
        widget.configure(state="normal")
        widget.insert("end",*chunks)
        widget.see("end")
        widget.configure(state="disabled")

    def _render_logs(self):
        for w in (self.main_log, self.delivery_log):
            w.configure(state="normal")
            w.delete("1.0", "end")
            w.configure(state="disabled")
        visible=[entry for entry in self._log if self._visible(entry[1])]
        self._write_batch(self.main_log,[entry for entry in visible if entry[2]=='main'])
        self._write_batch(self.delivery_log,[entry for entry in visible if entry[2]!='main'])

    def clear_logs(self):
        self._log.clear()
        self._render_logs()

    def shutdown(self):
        for view in self._settings_views:view.shutdown()
        self._closed = True
        if self._drain_job is not None:
            self.after_cancel(self._drain_job);self._drain_job=None
        self._stop.set()
        if self._worker and self._worker.is_alive():
            self._worker.join(timeout=0.2)

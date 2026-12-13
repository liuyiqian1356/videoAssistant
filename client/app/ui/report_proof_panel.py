"""Reporting defaults and a standalone, verifiable evidence export."""
import queue
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import ttk,filedialog,messagebox
from PIL import Image,ImageTk,ImageOps

from .. import report_settings
from ..dedup.processor import ProcessingCancelled
from . import theme
from .log_style import configure_log,log_tags


class ReportProofPanel(ttk.Frame):
    def __init__(self,master):
        super().__init__(master,padding=(24,20));self.closed=False;self.running=False;self.events=queue.Queue();self.stop=threading.Event()
        self.vars={k:tk.StringVar(value=v) for k,v in report_settings.DEFAULTS.items()};self.folder=tk.StringVar();self.status=tk.StringVar(value='默认资料仅保存在本机。每次交付按任务开始时的资料生成。')
        ttk.Label(self,text='报审与制作证明',style='Title.TLabel').pack(anchor='w',pady=(0,14))
        tabs=ttk.Notebook(self);tabs.pack(fill='both',expand=True)
        config=ttk.Frame(tabs,padding=20);proof=ttk.Frame(tabs,padding=20);submission=ttk.Frame(tabs,padding=20)
        tabs.add(config,text='报审默认资料');tabs.add(proof,text='结构化证明包');tabs.add(submission,text='报审材料打包')
        config.columnconfigure(0,weight=2);config.columnconfigure(1,weight=1)
        form=ttk.Frame(config,style='Card.TFrame',padding=16);form.grid(row=0,column=0,sticky='nsew',padx=(0,16));form.columnconfigure(1,weight=1)
        labels=[('institution','报审机构'),('investment_wan','总投资额（万元）'),('actor_pay_percent','演员总片酬占比（%）'),('signatory_role','签署人职务'),('signatory','签署人姓名'),('report_date','填报日期（留空自动）')]
        for i,(key,label) in enumerate(labels):
            ttk.Label(form,text=label,style='Card.TLabel').grid(row=i,column=0,sticky='w',pady=9,padx=(0,12))
            ttk.Entry(form,textvariable=self.vars[key]).grid(row=i,column=1,sticky='ew',pady=9)
        for i,(key,label) in enumerate([('seal','公章'),('signature','签名')],len(labels)):
            ttk.Label(form,text=label,style='Card.TLabel').grid(row=i,column=0,sticky='w',pady=9)
            row=ttk.Frame(form,style='Card.TFrame');row.grid(row=i,column=1,sticky='ew')
            ttk.Button(row,text='导入并去白底',command=lambda k=key:self.import_mark(k)).pack(side='left')
            ttk.Button(row,text='清除',command=lambda k=key:self.vars[k].set('')).pack(side='left',padx=6)
        ttk.Label(form,text='日期格式 YYYY-MM-DD；空项保留“待填写”，金额不会根据模型猜测。',style='Muted.TLabel',wraplength=470).grid(row=8,column=0,columnspan=2,sticky='w',pady=14)
        bar=ttk.Frame(form,style='Card.TFrame');bar.grid(row=9,column=0,columnspan=2,sticky='ew')
        ttk.Button(bar,text='保存默认资料',style='Accent.TButton',command=self.save).pack(side='left')
        ttk.Button(bar,text='预览报告',command=self.preview).pack(side='left',padx=8)
        ttk.Button(bar,text='模板库与字段校准…',command=self.templates).pack(side='left')
        self.preview_label=ttk.Label(config,anchor='center');self.preview_label.grid(row=0,column=1,sticky='n')
        ttk.Label(proof,text='选择作品输出目录，将已生成的分镜、提示词、资产、报告、演示与截图整理为ZIP。',wraplength=780).pack(anchor='w')
        row=ttk.Frame(proof);row.pack(fill='x',pady=16)
        ttk.Entry(row,textvariable=self.folder).pack(side='left',fill='x',expand=True)
        ttk.Button(row,text='选择作品目录',command=self.choose).pack(side='left',padx=8)
        ttk.Label(proof,text='包含：可打开的索引页、项目快照JSON、分镜与资产CSV、实际素材、SHA-256清单。\n不归档个人模型配置、卡密和缓存日志；原片片段明确标注来源。生成后自动验证ZIP和文件哈希。',foreground=theme.MUTED,wraplength=760).pack(anchor='w',pady=(0,16))
        bar=ttk.Frame(proof);bar.pack(fill='x')
        self.export_btn=ttk.Button(bar,text='生成结构化证明包',style='Accent.TButton',command=self.export);self.export_btn.pack(side='left')
        ttk.Button(bar,text='停止',command=self.stop.set).pack(side='left',padx=8)
        self.log=tk.Text(proof,height=8,state='disabled',wrap='word');self.log.pack(fill='both',expand=True,pady=12);configure_log(self.log)
        ttk.Label(submission,text='将现有成片与交付材料整理为报审包，先检查缺项，再打包。',wraplength=780).pack(anchor='w')
        row=ttk.Frame(submission);row.pack(fill='x',pady=12)
        ttk.Entry(row,textvariable=self.folder).pack(side='left',fill='x',expand=True)
        ttk.Button(row,text='选择作品目录',command=self.choose).pack(side='left',padx=8)
        self.include_videos=tk.BooleanVar(value=True)
        ttk.Checkbutton(submission,text='包含最终分集成片（取消后仅打包报审资料）',variable=self.include_videos).pack(anchor='w')
        ttk.Label(submission,text='检查文件存在性和任务记录，列明缺项；请按提交平台的实际要求复核。大体积成片采用直接存储，减少压缩耗时。',foreground=theme.MUTED,wraplength=780).pack(anchor='w',pady=10)
        row=ttk.Frame(submission);row.pack(fill='x')
        self.inspect_btn=ttk.Button(row,text='检查报审材料',command=lambda:self.submission(check_only=True));self.inspect_btn.pack(side='left')
        self.submission_btn=ttk.Button(row,text='生成报审材料包',style='Accent.TButton',command=self.submission);self.submission_btn.pack(side='left',padx=8)
        ttk.Button(row,text='停止',command=self.stop.set).pack(side='left')
        self.materials_tree=ttk.Treeview(submission,columns=('category','size'),show='tree headings',height=7)
        self.materials_tree.heading('#0',text='文件');self.materials_tree.column('#0',width=420)
        self.materials_tree.heading('category',text='类别');self.materials_tree.column('category',width=120)
        self.materials_tree.heading('size',text='大小（MB）');self.materials_tree.column('size',width=100)
        self.materials_tree.pack(fill='both',expand=True,pady=12)
        self.submission_log=tk.Text(submission,height=5,state='disabled',wrap='word');self.submission_log.pack(fill='x');configure_log(self.submission_log)
        ttk.Label(self,textvariable=self.status,wraplength=820).pack(fill='x',pady=8)
        try:
            for key,value in report_settings.load().items():self.vars[key].set(value)
        except Exception as error:self.status.set('默认资料读取失败，请重新保存：'+str(error))
        self.timer=self.after(100,self.poll)

    def values(self):return {k:v.get() for k,v in self.vars.items()}
    def save(self):
        try:report_settings.save(self.values());self.status.set('报审默认资料已保存，后续成本报告使用此配置。')
        except Exception as error:messagebox.showerror('保存失败',str(error),parent=self)
    def import_mark(self,kind):
        path=filedialog.askopenfilename(parent=self,title='选择公章或签名图片',filetypes=[('图片','*.png *.jpg *.jpeg *.webp')])
        if path:
            try:self.vars[kind].set(report_settings.import_mark(path,kind));self.status.set('图片已复制到本地资料库并去白底，请保存默认资料。')
            except Exception as error:messagebox.showerror('导入失败',str(error),parent=self)
    def preview(self):
        try:
            profile=report_settings.validate(self.values());target=report_settings.directory()/'preview.png'
            report_settings.render_cost_report(target,'示例作品（仅预览）','24',24*120,profile)
            with Image.open(target) as image:self.preview_label.photo=ImageTk.PhotoImage(ImageOps.contain(image,(260,440)))
            self.preview_label.configure(image=self.preview_label.photo)
            self.status.set('已预览当前未保存资料，实际交付按真实作品信息填入。')
        except Exception as error:messagebox.showerror('预览失败',str(error),parent=self)
    def templates(self):
        from .template_dialog import manage_templates
        def selected(path):
            self.vars['cost_template'].set(path)
            self.save()
        manage_templates(self,selected,self.vars['cost_template'].get())

    def choose(self):
        if self.running:return
        path=filedialog.askdirectory(parent=self,title='选择作品输出目录')
        if path:self.folder.set(path)
    def export(self):
        if self.running:return
        path=Path(self.folder.get())
        if not self.folder.get() or not path.is_dir():messagebox.showwarning('选择目录','请先选择作品输出目录',parent=self);return
        self.stop.clear();self.running=True;self.buttons_state('disabled')
        def worker():
            from ..proof_package import build_proof
            try:
                build_proof(path,should_stop=self.stop.is_set,log=lambda *x:self.events.put(('log',str(x[-1]))),progress=lambda text,value:self.events.put(('status',text)))
                self.events.put(('done','证明包已生成并校验；可在作品目录中找到“制作证明包.zip”。'))
            except ProcessingCancelled:self.events.put(('done','已停止，原有证明包保留。'))
            except Exception as error:self.events.put(('log','证明包生成失败 — '+str(error)));self.events.put(('done','未完成，可再次点击重试；其他交付未改动。'))
        threading.Thread(target=worker,daemon=True).start()
    def buttons_state(self,state):
        for button in (self.export_btn,self.inspect_btn,self.submission_btn):button.configure(state=state)

    def submission(self,check_only=False):
        if self.running:return
        path=Path(self.folder.get())
        if not self.folder.get().strip() or not path.is_dir():messagebox.showwarning('选择目录','请先选择作品输出目录',parent=self);return
        include=self.include_videos.get();self.stop.clear();self.running=True;self.buttons_state('disabled')
        self.status.set('正在检查报审材料…')
        def worker():
            from ..submission_package import inspect_materials,build_submission
            emit=lambda *x:self.events.put(('submission_log',str(x[-1])))
            try:
                report=inspect_materials(path,include);self.events.put(('submission_report',report))
                for issue in report['issues']:emit('报审检查提示：'+issue)
                if self.stop.is_set():raise ProcessingCancelled()
                if check_only:self.events.put(('done',f'检查完成：{len(report["files"])} 个文件，{report["totalBytes"]/1024**2:.1f} MB，{len(report["issues"])} 项提示。'))
                else:
                    build_submission(path,include,self.stop.is_set,emit,lambda text,value:self.events.put(('status',text+f' {value}%')))
                    self.events.put(('done','报审材料包已生成并校验：作品目录 / 报审材料包.zip。请按检查清单复核缺项。'))
            except ProcessingCancelled:self.events.put(('done','已停止，原有报审包保留。'))
            except Exception as error:emit(f'报审检查或打包失败 — {type(error).__name__}：{error}');self.events.put(('done','未完成，可再次点击重试；现有交付文件保留。'))
        threading.Thread(target=worker,daemon=True).start()

    def poll(self):
        if self.closed:return
        while True:
            try:kind,value=self.events.get_nowait()
            except queue.Empty:break
            if kind in ('log','submission_log'):
                widget=self.log if kind=='log' else self.submission_log
                widget.configure(state='normal');widget.insert('end',value+'\n',log_tags(value));widget.see('end');widget.configure(state='disabled')
            elif kind=='submission_report':
                self.materials_tree.delete(*self.materials_tree.get_children())
                for row in value['files']:self.materials_tree.insert('', 'end',text=row['path'],values=(row['category'],f'{row["bytes"]/1024**2:.2f}'))
            else:self.status.set(value)
            if kind=='done':self.running=False;self.buttons_state('normal')
        self.timer=self.after(100,self.poll)
    def shutdown(self):
        self.closed=True;self.stop.set()
        if self.timer:self.after_cancel(self.timer)

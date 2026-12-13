"""Independent paginated rail delivery from existing project material."""
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog,messagebox,ttk
from .. import rail_delivery
from ..dedup.processor import ProcessingCancelled
from .log_style import configure_log,log_tags
from . import theme


class RailPanel(ttk.Frame):
    def __init__(self,master):
        super().__init__(master,padding=(24,20));self.closed=False;self.running=False;self.events=queue.Queue();self.stop_event=threading.Event();self.worker=None
        self.folder=tk.StringVar();self.seconds=tk.StringVar(value='120');self.status=tk.StringVar(value='选择已有分镜工程或内容分析的作品输出目录。')
        ttk.Label(self,text='分轨长图交付',style='Title.TLabel').pack(anchor='w')
        ttk.Label(self,text='按集展示真实镜头、音频波形和已有对白；长视频自动分页。没有转写字幕时明确留空。',wraplength=850,foreground=theme.MUTED).pack(anchor='w',pady=(6,14))
        row=ttk.Frame(self);row.pack(fill='x')
        ttk.Entry(row,textvariable=self.folder).pack(side='left',fill='x',expand=True)
        self.choose_btn=ttk.Button(row,text='选择作品目录',command=self.choose);self.choose_btn.pack(side='left',padx=8)
        self.load_btn=ttk.Button(row,text='读取集数',command=self.load);self.load_btn.pack(side='left')
        self.table=ttk.Treeview(self,columns=('duration','shots','dialogue'),show='tree headings',selectmode='extended',height=9)
        self.table.heading('#0',text='集数');self.table.heading('duration',text='工程时长（秒）');self.table.heading('shots',text='镜头数');self.table.heading('dialogue',text='转写对白数')
        self.table.column('#0',width=140);self.table.column('duration',width=160);self.table.column('shots',width=100);self.table.column('dialogue',width=140)
        self.table.pack(fill='both',expand=True,pady=14)
        ttk.Label(self,text='可按住 Ctrl / Command 选择多集；不选择时导出目录中的全部集数。',foreground=theme.MUTED).pack(anchor='w')
        controls=ttk.Frame(self);controls.pack(fill='x',pady=12)
        ttk.Label(controls,text='每页时长').pack(side='left');self.seconds_entry=ttk.Entry(controls,textvariable=self.seconds,width=7);self.seconds_entry.pack(side='left',padx=6)
        ttk.Label(controls,text='秒（30～600），每页固定2000×1100，完整对白保存到配套清单').pack(side='left')
        bar=ttk.Frame(self);bar.pack(fill='x')
        self.export_btn=ttk.Button(bar,text='生成分轨长图',style='Accent.TButton',command=self.export);self.export_btn.pack(side='left')
        self.retry_btn=ttk.Button(bar,text='修复未完成集数',style='Repair.TButton',command=self.export)
        self.stop_btn=ttk.Button(bar,text='停止',command=self.stop_event.set,state='disabled');self.stop_btn.pack(side='left',padx=8)
        ttk.Button(bar,text='打开交付目录',command=self.open_output).pack(side='right')
        ttk.Label(self,textvariable=self.status,wraplength=850).pack(fill='x',pady=8)
        from tkinter.scrolledtext import ScrolledText
        self.log=ScrolledText(self,height=7,state='disabled',wrap='word');configure_log(self.log);self.log.pack(fill='both',expand=True)
        self.timer=self.after(150,self.poll)

    def choose(self):
        folder=filedialog.askdirectory(parent=self,title='选择已有工程图或分析缓存的作品目录')
        if folder:self.folder.set(folder);self.load()

    def load(self):
        if self.running:return
        try:
            rows=rail_delivery.episodes(Path(self.folder.get()));self.table.delete(*self.table.get_children())
            for row in rows:self.table.insert('','end',iid=str(row['episode']),text=f"第{row['episode']}集",values=(f"{row['durationMs']/1000:.1f}",len(row.get('shots',[])),len(row.get('transcript',[]))))
            self.status.set(f'已读取 {len(rows)} 集。完整内容将保存到作品目录下的“分轨长图”。')
        except Exception as error:messagebox.showerror('读取失败',str(error),parent=self)

    def export(self):
        if self.running:return
        try:
            folder=Path(self.folder.get()).resolve();seconds=int(self.seconds.get())
            if not folder.is_dir():raise ValueError('请选择现有作品输出目录')
            if not 30<=seconds<=600:raise ValueError('每页时间请设为30～600秒')
            selected=[int(key) for key in self.table.selection()] or None
        except Exception as error:messagebox.showwarning('设置有误',str(error),parent=self);return
        self.running=True;self.stop_event.clear();self.retry_btn.pack_forget();self.stop_btn.configure(state='normal')
        for widget in (self.choose_btn,self.load_btn,self.export_btn,self.seconds_entry):widget.configure(state='disabled')
        def worker():
            try:
                result=rail_delivery.export_rails(folder,page_seconds=seconds,selected=selected,should_stop=self.stop_event.is_set,
                    log=lambda _,message:self.events.put(('log',message)),progress=lambda stage,p:self.events.put(('status',f'{stage} · {p}%')))
                self.events.put(('result',result))
            except ProcessingCancelled:self.events.put(('error','分轨导出已停止；已交付文件保留，可继续补全。'))
            except Exception as error:self.events.put(('error',f'分轨导出失败 — {type(error).__name__}：{error}'))
            finally:self.events.put(('done',None))
        self.worker=threading.Thread(target=worker,daemon=True,name='rail-export');self.worker.start()

    def open_output(self):
        path=Path(self.folder.get())/'分轨长图'
        if path.is_dir():
            import webbrowser
            webbrowser.open((path/'index.html').resolve().as_uri() if (path/'index.html').is_file() else path.resolve().as_uri())

    def poll(self):
        if self.closed:return
        try:
            while True:
                kind,value=self.events.get_nowait()
                if kind=='done':
                    self.running=False;self.stop_btn.configure(state='disabled')
                    for widget in (self.choose_btn,self.load_btn,self.export_btn,self.seconds_entry):widget.configure(state='normal')
                elif kind=='result':
                    self.status.set(f"分轨交付结束：成功 {value['ok']} 集，未完成 {value['failed']} 集")
                    if value['failed']:self.retry_btn.pack(side='left',padx=8)
                elif kind=='status':self.status.set(value)
                else:
                    self.log.configure(state='normal');self.log.insert('end',value+'\n',log_tags(value));self.log.see('end');self.log.configure(state='disabled')
                    if kind=='error':self.status.set(value);self.retry_btn.pack(side='left',padx=8)
        except queue.Empty:pass
        self.timer=self.after(150,self.poll)

    def shutdown(self):
        self.closed=True;self.stop_event.set()
        if self.timer:self.after_cancel(self.timer)

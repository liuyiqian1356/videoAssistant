"""Explicit local model import and real vocal/accompaniment export."""
from pathlib import Path
import json
import queue
import threading
import tkinter as tk
from tkinter import filedialog,messagebox,ttk
from .. import audio_separation as audio
from ..dedup.processor import ProcessingCancelled
from .log_style import configure_log,log_tags
from . import theme


class AudioSeparationPanel(ttk.Frame):
    def __init__(self,master):
        super().__init__(master,padding=(24,20));self.running=False;self.closed=False;self.events=queue.Queue();self.stop_event=threading.Event();self.last_action=None
        self.source=tk.StringVar();self.output=tk.StringVar();self.model=tk.StringVar();self.denoise=tk.BooleanVar(value=True);self.status=tk.StringVar(value='选择视频或音频，导入公开MDX模型后可离线分离。')
        from ..dedup.settings_store import _path
        self.config_path=_path().parent/'audio-model.json'
        try:self.model.set(json.loads(self.config_path.read_text(encoding='utf-8')).get('model',''))
        except (OSError,ValueError):pass
        ttk.Label(self,text='人声与伴奏分离',style='Title.TLabel').pack(anchor='w')
        ttk.Label(self,text='本地 ONNX 模型推理，分别输出人声与伴奏 WAV，不调用剪映或云端API。',foreground=theme.MUTED).pack(anchor='w',pady=(6,18))
        self.controls=[]
        for label,var,command in [('视频 / 音频',self.source,self.choose_source),('保存目录',self.output,self.choose_output),('分离模型',self.model,self.choose_model)]:
            row=ttk.Frame(self);row.pack(fill='x',pady=6);ttk.Label(row,text=label,width=12).pack(side='left');entry=ttk.Entry(row,textvariable=var);entry.pack(side='left',fill='x',expand=True,padx=10)
            button=ttk.Button(row,text='选择',command=command);button.pack(side='right');self.controls.extend([entry,button])
        ttk.Label(self,text='支持模型：'+audio.MODEL_NAME+'。导入时核对完整SHA-256；模型权重需单独获取。',wraplength=850,foreground=theme.MUTED).pack(anchor='w',pady=10)
        ttk.Button(self,text='复制官方模型下载地址',command=self.copy_url).pack(anchor='w')
        box=ttk.Checkbutton(self,text='双推理降噪（音质更稳，处理更慢）',variable=self.denoise,style='Card.TCheckbutton');box.pack(anchor='w',pady=14);self.controls.append(box)
        bar=ttk.Frame(self);bar.pack(fill='x',pady=10)
        button=ttk.Button(bar,text='开始分离',style='Accent.TButton',command=self.separate);button.pack(side='left');self.controls.append(button)
        self.retry_btn=ttk.Button(bar,text='重试未完成分离',style='Repair.TButton',command=self.retry)
        self.stop_btn=ttk.Button(bar,text='停止',command=self.stop_event.set,state='disabled');self.stop_btn.pack(side='right')
        self.progress=ttk.Progressbar(self,maximum=100);self.progress.pack(fill='x',pady=6)
        ttk.Label(self,textvariable=self.status,wraplength=850).pack(anchor='w',pady=8)
        from tkinter.scrolledtext import ScrolledText
        self.log=ScrolledText(self,height=12,wrap='word',state='disabled');self.log.pack(fill='both',expand=True);configure_log(self.log)
        self.timer=self.after(150,self.poll)

    def choose_source(self):
        path=filedialog.askopenfilename(parent=self,filetypes=[('媒体','*.mp4 *.mov *.mkv *.avi *.webm *.wav *.mp3 *.flac *.m4a *.aac')])
        if path:
            self.source.set(path)
            if not self.output.get():self.output.set(str(Path(path).parent/'人声分离'))

    def choose_output(self):
        path=filedialog.askdirectory(parent=self)
        if path:self.output.set(path)

    def choose_model(self):
        path=filedialog.askopenfilename(parent=self,title='导入 '+audio.MODEL_NAME,filetypes=[('ONNX模型','*.onnx')])
        if path:self.model.set(path);self.status.set('模型将在开始分离时校验，避免界面等待大文件读取。')

    def copy_url(self):
        self.clipboard_clear();self.clipboard_append(audio.MODEL_URL);self.status.set('官方模型下载地址已复制；下载后用“分离模型 → 选择”导入。')

    def separate(self):
        if self.running:return
        source=Path(self.source.get());model=Path(self.model.get());folder=Path(self.output.get())
        if not self.source.get().strip() or not source.is_file() or not model.is_file() or not self.output.get().strip():
            messagebox.showwarning('资料不完整','请选择源文件、保存目录和MDX模型。',parent=self);return
        denoise=self.denoise.get()
        def action():
            audio.model_info(model,self.stop_event.is_set)
            from ..subtitle_workbench import atomic_text
            atomic_text(self.config_path,json.dumps({'model':str(model.resolve())},ensure_ascii=False))
            return audio.separate(source,folder,model,stop=self.stop_event.is_set,log=lambda text:self.events.put(('log',text)),progress=lambda p:self.events.put(('progress',p)),denoise=denoise)
        self.start(action)

    def start(self,action):
        if self.running:return
        self.running=True;self.last_action=action;self.stop_event.clear();self.retry_btn.pack_forget();self.stop_btn.configure(state='normal');self.status.set('正在核对源文件和模型…');self.progress['value']=0
        for widget in self.controls:widget.configure(state='disabled')
        def worker():
            try:self.events.put(('result',action()))
            except ProcessingCancelled:self.events.put(('error','已停止，已有交付保留，可以重试。'))
            except Exception as error:self.events.put(('error',f'{type(error).__name__}：{error}'))
            finally:self.events.put(('done',None))
        threading.Thread(target=worker,daemon=True,name='audio-separation').start()

    def retry(self):
        if self.last_action:self.start(self.last_action)

    def poll(self):
        if self.closed:return
        try:
            while True:
                kind,value=self.events.get_nowait()
                if kind=='done':
                    self.running=False;self.stop_btn.configure(state='disabled')
                    for widget in self.controls:widget.configure(state='normal')
                elif kind=='progress':self.progress['value']=value
                elif kind=='result':self.status.set('分离已交付：'+str(value['folder']))
                elif kind=='error':self.status.set(value);self.append_log('人声分离未完成 — '+value);self.retry_btn.pack(side='left',padx=8)
                else:self.append_log(value);self.status.set(value)
        except queue.Empty:pass
        self.timer=self.after(150,self.poll)

    def append_log(self,text):
        self.log.configure(state='normal');self.log.insert('end',str(text)+'\n',log_tags(text));self.log.see('end');self.log.configure(state='disabled')

    def shutdown(self):
        self.closed=True;self.stop_event.set()
        if self.timer:self.after_cancel(self.timer)

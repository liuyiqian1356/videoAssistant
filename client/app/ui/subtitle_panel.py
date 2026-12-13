"""Human subtitle correction, timing and style; cloud credentials are unnecessary."""
import copy
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk
from .. import subtitle_workbench as sub
from .. import subtitle_workflow as workflow
from ..dedup.processor import ProcessingCancelled
from .log_style import configure_log, log_tags


class SubtitlePanel(ttk.Frame):
    def __init__(self,master):
        super().__init__(master,padding=(24,18))
        self.cues=[];self.running=False;self.closed=False;self.stop_event=threading.Event();self.events=queue.Queue();self._worker=None;self.last_action=None;self.prepared=None
        self.video=tk.StringVar();self.start_var=tk.StringVar(value='0');self.end_var=tk.StringVar(value='2');self.offset=tk.StringVar(value='0')
        self.size=tk.StringVar(value='30');self.color=tk.StringVar(value='#FFFFFF');self.outline=tk.StringVar(value='2');self.margin=tk.StringVar(value='35');self.position=tk.StringVar(value='底部');self.model=tk.StringVar(value='small');self.status=tk.StringVar(value='导入 SRT / VTT 或内容分析缓存，然后校对文字和时间。')
        ttk.Label(self,text='字幕校对与重烧',style='Title.TLabel').pack(anchor='w')
        ttk.Label(self,text='准备字幕 → 校对文字与时间 → 可选AI改写并确认 → 生成视频。擦除、转写的成功结果可复用。',wraplength=850).pack(anchor='w',pady=(6,12))
        self.controls=[]
        self.erase_var=tk.BooleanVar(value=False);self.top_var=tk.StringVar(value='60');self.bottom_var=tk.StringVar(value='98');self.rewrite_prompt=tk.StringVar()
        source=ttk.Frame(self);source.pack(fill='x')
        ttk.Label(source,text='源视频').pack(side='left');entry=ttk.Entry(source,textvariable=self.video);entry.pack(side='left',fill='x',expand=True,padx=8);self.controls.append(entry)
        self.button(source,'选择视频',self.choose_video).pack(side='left')
        imports=ttk.Frame(self);imports.pack(fill='x',pady=8)
        self.button(imports,'导入 SRT / VTT',self.import_subtitles).pack(side='left')
        self.button(imports,'导入分析字幕缓存',self.import_analysis).pack(side='left',padx=6)
        model=ttk.Combobox(imports,textvariable=self.model,values=['tiny','base','small','medium'],width=8,state='readonly');model.pack(side='left',padx=(16,4));self.controls.append(model)
        self.button(imports,'本地语音转写',self.transcribe).pack(side='left')
        process=ttk.Frame(self);process.pack(fill='x',pady=(0,8))
        self.button(process,'准备字幕流程',self.prepare_workflow,accent=True).pack(side='left')
        check=ttk.Checkbutton(process,text='同时擦除原字幕',variable=self.erase_var,style='Card.TCheckbutton');check.pack(side='left',padx=8);self.controls.append(check)
        ttk.Label(process,text='区域距顶部').pack(side='left')
        for var in (self.top_var,self.bottom_var):
            entry=ttk.Entry(process,textvariable=var,width=4);entry.pack(side='left',padx=3);self.controls.append(entry)
            ttk.Label(process,text='%').pack(side='left')
        self.button(process,'AI改写草稿…',self.rewrite).pack(side='right')
        pane=ttk.Panedwindow(self,orient='horizontal');pane.pack(fill='both',expand=True,pady=(2,8))
        left=ttk.Frame(pane);right=ttk.Frame(pane);pane.add(left,weight=3);pane.add(right,weight=2)
        self.tree=ttk.Treeview(left,columns=('start','end','text'),show='headings',height=10,selectmode='browse')
        for key,label,width in [('start','开始（秒）',85),('end','结束（秒）',85),('text','字幕',320)]:
            self.tree.heading(key,text=label);self.tree.column(key,width=width,stretch=key=='text')
        scroll=ttk.Scrollbar(left,orient='vertical',command=self.tree.yview);self.tree.configure(yscrollcommand=scroll.set);scroll.pack(side='right',fill='y');self.tree.pack(fill='both',expand=True);self.tree.tag_configure('overlap',foreground='#c62828');self.tree.bind('<<TreeviewSelect>>',self.select)
        ttk.Label(right,text='校对所选字幕',style='PageSection.TLabel').pack(anchor='w')
        times=ttk.Frame(right);times.pack(fill='x',pady=8)
        for label,var in [('开始秒',self.start_var),('结束秒',self.end_var)]:
            ttk.Label(times,text=label).pack(side='left');entry=ttk.Entry(times,textvariable=var,width=9);entry.pack(side='left',padx=(4,10));self.controls.append(entry)
        self.text=tk.Text(right,height=5,width=28,wrap='word',font=('TkDefaultFont',11),relief='flat',highlightthickness=1,highlightbackground='#cbd5e1');self.text.pack(fill='both',expand=True);self.controls.append(self.text)
        edit=ttk.Frame(right);edit.pack(fill='x',pady=8)
        self.button(edit,'保存本条',self.update_cue,accent=True).pack(side='left')
        self.button(edit,'新增',self.add_cue).pack(side='left',padx=6)
        self.button(edit,'删除本条',self.remove_cue).pack(side='left')
        shift=ttk.Frame(right);shift.pack(fill='x')
        ttk.Label(shift,text='整体偏移（秒）').pack(side='left');entry=ttk.Entry(shift,textvariable=self.offset,width=7);entry.pack(side='left',padx=6);self.controls.append(entry)
        self.button(shift,'应用偏移',self.shift).pack(side='left')
        style=ttk.LabelFrame(self,text='重烧样式 · 字号和边距按720高画面等比例缩放',padding=10);style.pack(fill='x')
        for label,var,width in [('字号',self.size,5),('描边',self.outline,4),('边距',self.margin,5)]:
            ttk.Label(style,text=label).pack(side='left');entry=ttk.Entry(style,textvariable=var,width=width);entry.pack(side='left',padx=(4,12));self.controls.append(entry)
        box=ttk.Combobox(style,textvariable=self.position,values=['底部','顶部'],state='readonly',width=7);box.pack(side='left');self.controls.append(box)
        self.button(style,'文字颜色',self.choose_color).pack(side='left',padx=8);ttk.Label(style,textvariable=self.color).pack(side='left')
        export=ttk.Frame(self);export.pack(fill='x',pady=12)
        self.button(export,'导出 SRT',lambda:self.save('srt')).pack(side='left')
        self.button(export,'导出 ASS（含样式）',lambda:self.save('ass')).pack(side='left',padx=6)
        self.button(export,'生成字幕视频',self.burn,accent=True).pack(side='left')
        self.retry_btn=ttk.Button(export,text='重试未完成操作',style='Repair.TButton',command=self.retry)
        self.stop_btn=ttk.Button(export,text='停止',command=self.stop_event.set,state='disabled');self.stop_btn.pack(side='right')
        ttk.Label(self,textvariable=self.status,wraplength=850).pack(fill='x')
        from tkinter.scrolledtext import ScrolledText
        self.log=ScrolledText(self,height=3,state='disabled',wrap='word');configure_log(self.log);self.log.pack(fill='x',pady=(8,0))
        self.timer=self.after(150,self.poll)

    def button(self,parent,text,command,accent=False):
        button=ttk.Button(parent,text=text,command=command,style='Accent.TButton' if accent else 'TButton');self.controls.append(button);return button

    def choose_video(self):
        path=filedialog.askopenfilename(parent=self,title='选择字幕对应视频',filetypes=[('视频','*.mp4 *.mov *.mkv *.avi *.webm')])
        if path:self.video.set(path);self.prepared=None

    def confirm_replace(self):
        return not self.cues or messagebox.askyesno('替换字幕','将替换当前校对内容。请先导出需要保留的修改，是否继续？',parent=self)

    def import_subtitles(self):
        path=filedialog.askopenfilename(parent=self,filetypes=[('字幕','*.srt *.vtt')])
        if not path or not self.confirm_replace():return
        try:self.cues=sub.read_subtitles(Path(path));self.refresh();self.status.set(f'已导入 {len(self.cues)} 条字幕')
        except Exception as error:messagebox.showerror('导入失败',str(error),parent=self)

    def import_analysis(self):
        path=filedialog.askopenfilename(parent=self,title='选择作品 .delivery-cache/analysis-XXXX.json',filetypes=[('分析缓存','*.json')])
        if not path or not self.confirm_replace():return
        try:
            self.cues=sub.from_analysis(path)
            import json
            data=json.loads(Path(path).read_text(encoding='utf-8'));self.video.set(data.get('video_path',''));self.refresh();self.status.set(f'已导入 {len(self.cues)} 条转写字幕')
        except Exception as error:messagebox.showerror('导入失败',str(error),parent=self)

    def transcribe(self):
        path=Path(self.video.get())
        if not path.is_file():messagebox.showwarning('请选择视频','先选择需要转写的视频。',parent=self);return
        if not self.confirm_replace():return
        model=self.model.get()
        def action():
            from ..storyboard.transcript import transcribe
            rows=transcribe(path,model_size=model,on_progress=self.emit,should_stop=self.stop_event.is_set)
            return sub.validate([sub.Cue(row.start,row.end,row.text) for row in rows],allow_overlap=True)
        self.start(action)

    def prepare_workflow(self):
        try:
            source=Path(self.video.get())
            if not source.is_file():raise ValueError('先选择原视频')
            from ..dedup.processor import VideoSettings
            settings=VideoSettings(erase_subtitles=True,subtitle_top=float(self.top_var.get()),subtitle_bottom=float(self.bottom_var.get()))
            settings.validate()
        except Exception as error:messagebox.showwarning('字幕流程设置',str(error),parent=self);return
        if not self.confirm_replace():return
        erase=self.erase_var.get();model=self.model.get()
        self.start(lambda:workflow.prepare(source,erase=erase,model_size=model,settings=settings,stop=self.stop_event.is_set,log=self.emit))

    def rewrite(self):
        try:sub.validate(self.cues,allow_overlap=True)
        except Exception as error:messagebox.showwarning('请先准备字幕',str(error),parent=self);return
        from tkinter import simpledialog
        prompt=simpledialog.askstring('AI改写草稿','补充润色要求（可留空；原意、事实与时间轴保持不变）',initialvalue=self.rewrite_prompt.get(),parent=self)
        if prompt is None:return
        self.rewrite_prompt.set(prompt);cues=copy.deepcopy(self.cues)
        source=Path(self.video.get());folder=workflow.workspace(source) if source.is_file() else None
        self.start(lambda:workflow.rewrite_draft(cues,prompt,stop=self.stop_event.is_set,log=self.emit,cache_dir=folder))

    def review_rewrite(self,result):
        window=tk.Toplevel(self);window.title('人工确认字幕改写');window.geometry('900x600');window.transient(self.winfo_toplevel());window.grab_set()
        ttk.Label(window,text='逐条对照原文与草稿。请确认原意、称谓和剧情事实，采用后仍可逐条校对。',wraplength=850).pack(fill='x',padx=16,pady=12)
        from tkinter.scrolledtext import ScrolledText
        text=ScrolledText(window,wrap='word',font=('TkDefaultFont',11));text.pack(fill='both',expand=True,padx=16)
        for i,(original,revised) in enumerate(zip(result['original'],result['cues']),1):
            text.insert('end',f"第{i}条 · {original['start']:.3f}—{original['end']:.3f}秒\n原文：{original['text']}\n草稿：{revised['text']}\n\n")
        text.configure(state='disabled')
        def approve():
            self.cues=[sub.Cue(**row) for row in result['cues']];self.refresh()
            source=Path(self.video.get())
            if source.is_file():
                try:workflow._json(workflow.workspace(source)/'已确认改写.json',dict(result,approved=True))
                except OSError as error:self.append_log(f'改写已采用，但确认记录保存失败：{error}')
            self.status.set('改写草稿已由你确认采用，请校对后生成视频。');window.destroy()
        footer=ttk.Frame(window);footer.pack(fill='x',padx=16,pady=12)
        ttk.Button(footer,text='保留原文',command=window.destroy).pack(side='right')
        ttk.Button(footer,text='确认采用草稿',style='Accent.TButton',command=approve).pack(side='right',padx=10)
        self.wait_window(window)

    def refresh(self,selected=None):
        self.tree.delete(*self.tree.get_children())
        for i,cue in enumerate(self.cues):self.tree.insert('','end',iid=str(i),values=(f'{cue.start:.3f}',f'{cue.end:.3f}',cue.text.replace('\n',' / ')),tags=('overlap',) if i and cue.start<self.cues[i-1].end-.001 else ())
        if selected is not None and 0<=selected<len(self.cues):self.tree.selection_set(str(selected));self.tree.see(str(selected))

    def index(self):
        selected=self.tree.selection();return int(selected[0]) if selected else None

    def select(self,event=None):
        i=self.index()
        if i is not None:
            cue=self.cues[i];self.start_var.set(str(cue.start));self.end_var.set(str(cue.end));self.text.delete('1.0','end');self.text.insert('1.0',cue.text)

    def update_cue(self):
        i=self.index()
        if i is None:return
        try:
            cues=copy.deepcopy(self.cues);cues[i]=sub.Cue(float(self.start_var.get()),float(self.end_var.get()),self.text.get('1.0','end').strip());sub.validate(cues,allow_overlap=True);self.cues=cues;self.refresh(i);self.status.set('本条已更新，请导出字幕保存。')
        except Exception as error:messagebox.showwarning('字幕有误',str(error),parent=self)

    def add_cue(self):
        start=self.cues[-1].end if self.cues else 0;self.cues.append(sub.Cue(start,start+2,'新字幕'));self.refresh(len(self.cues)-1)

    def remove_cue(self):
        i=self.index()
        if i is not None:self.cues.pop(i);self.refresh(min(i,len(self.cues)-1))

    def shift(self):
        try:self.cues=sub.shift(self.cues,float(self.offset.get()));self.refresh();self.status.set('整体偏移已应用，请导出字幕保存。')
        except Exception as error:messagebox.showwarning('时间有误',str(error),parent=self)

    def choose_color(self):
        color=colorchooser.askcolor(self.color.get(),parent=self)[1]
        if color:self.color.set(color)

    def style(self):
        style=sub.Style(int(self.size.get()),self.color.get(),int(self.outline.get()),self.position.get(),int(self.margin.get()));style.validate();return style

    def save(self,kind):
        try:sub.validate(self.cues);style=self.style()
        except Exception as error:messagebox.showwarning('字幕有误',str(error),parent=self);return
        path=filedialog.asksaveasfilename(parent=self,defaultextension='.'+kind,filetypes=[('字幕','*.'+kind)])
        if path:
            cues=copy.deepcopy(self.cues);source=Path(self.video.get())
            def action():
                if Path(path).resolve()==source.resolve():raise ValueError('字幕文件不能覆盖源视频')
                info=sub.probe(source) if source.is_file() and kind=='ass' else {'width':1280,'height':720}
                text=sub.srt(cues) if kind=='srt' else sub.ass(cues,style,info['width'],info['height'])
                sub.atomic_text(Path(path),text);return Path(path)
            self.start(action)

    def burn(self):
        try:
            source=Path(self.video.get());sub.validate(self.cues);style=self.style()
            if not source.is_file():raise ValueError('先选择字幕对应的源视频')
        except Exception as error:messagebox.showwarning('无法导出',str(error),parent=self);return
        target=filedialog.asksaveasfilename(parent=self,initialdir=str(source.parent),initialfile=source.stem+'-字幕.mp4',defaultextension='.mp4')
        if target:
            cues=copy.deepcopy(self.cues)
            prepared=copy.deepcopy(self.prepared)
            if prepared and Path(prepared['source']).resolve()==source.resolve():
                self.start(lambda:workflow.burn_prepared(prepared,Path(target),cues,style,self.stop_event.is_set,self.emit))
            else:self.start(lambda:sub.burn(source,Path(target),cues,style,self.stop_event.is_set,self.emit))

    def emit(self,message):self.events.put(('log',message))

    def start(self,action):
        if self.running:return
        self.running=True;self.last_action=action;self.stop_event.clear();self.retry_btn.pack_forget();self.status.set('正在处理…');self.stop_btn.configure(state='normal')
        for control in self.controls:control.configure(state='disabled')
        def worker():
            try:self.events.put(('result',action()))
            except ProcessingCancelled:self.events.put(('error','操作已停止；已保存文件保留，可重试。'))
            except Exception as error:self.events.put(('error',f'{type(error).__name__}：{error}'))
            finally:self.events.put(('done',None))
        self._worker=threading.Thread(target=worker,daemon=True,name='subtitle-workbench');self._worker.start()

    def retry(self):
        if self.last_action:self.start(self.last_action)

    def poll(self):
        if self.closed:return
        try:
            while True:
                kind,value=self.events.get_nowait()
                if kind=='done':
                    self.running=False;self.stop_btn.configure(state='disabled')
                    for control in self.controls:control.configure(state='readonly' if isinstance(control,ttk.Combobox) else 'normal')
                elif kind=='result':
                    if isinstance(value,dict) and value.get('subtitlePrepared'):
                        self.prepared=value;self.cues=[sub.Cue(**row) for row in value['cues']];self.refresh();self.status.set('字幕流程已准备完成，校对后点击“生成字幕视频”。')
                    elif isinstance(value,dict) and value.get('subtitleRewrite'):
                        self.status.set('改写草稿已生成，等待人工确认。');self.review_rewrite(value)
                    elif isinstance(value,list):self.cues=sub.validate(value,allow_overlap=True);self.refresh();self.status.set(f'转写已完成：{len(value)} 条，请校对后导出。')
                    else:self.status.set(f'已交付：{value}')
                elif kind=='error':self.status.set(value);self.retry_btn.pack(side='left',padx=8);self.append_log('未完成 — '+value)
                elif kind=='log':self.append_log(value);self.status.set(value)
        except queue.Empty:pass
        self.timer=self.after(150,self.poll)

    def append_log(self,message):
        self.log.configure(state='normal');self.log.insert('end',message+'\n',log_tags(message));self.log.see('end');self.log.configure(state='disabled')

    def shutdown(self):
        self.closed=True;self.stop_event.set()
        if self.timer:self.after_cancel(self.timer)

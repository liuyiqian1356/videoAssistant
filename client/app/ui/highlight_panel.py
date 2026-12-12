"""Review candidates before exporting a hook/body timeline; all media work is off Tk."""
import copy
import queue
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import ttk,filedialog,messagebox
from PIL import ImageTk,Image

from .. import highlight
from ..project_preview import ShotPlayer
from ..dedup.processor import ProcessingCancelled
from . import theme
from .log_style import configure_log,log_tags


class HighlightPanel(ttk.Frame):
    def __init__(self,master):
        super().__init__(master,padding=(24,20))
        self.files=[];self.candidates=[];self.timeline=[];self.running=False;self.closed=False;self.last_action=None
        self.events=queue.Queue();self.stop_event=threading.Event();self.player=ShotPlayer();self._worker=None
        self.output=tk.StringVar();self.seconds=tk.StringVar(value='12');self.count=tk.StringVar(value='6');self.top_n=tk.StringVar(value='3');self.ai=tk.BooleanVar(value=False)
        self.start_var=tk.StringVar();self.end_var=tk.StringVar();self.status=tk.StringVar(value='选择视频后分析候选，人工确认后加入编排。')
        ttk.Label(self,text='高光与钩子剪辑',style='Title.TLabel').pack(anchor='w')
        ttk.Label(self,text='本地声画分析免费运行；可选AI视觉评分。候选仅供参考，编排与入出点由你确认。',foreground=theme.MUTED).pack(anchor='w',pady=(5,12))
        toolbar=ttk.Frame(self);toolbar.pack(fill='x')
        self.add_btn=ttk.Button(toolbar,text='选择视频',command=self.choose);self.add_btn.pack(side='left')
        self.clear_btn=ttk.Button(toolbar,text='清空素材',command=self.clear);self.clear_btn.pack(side='left',padx=6)
        ttk.Label(toolbar,text='每段秒数').pack(side='left',padx=(12,4));ttk.Entry(toolbar,textvariable=self.seconds,width=5).pack(side='left')
        ttk.Label(toolbar,text='每视频候选数').pack(side='left',padx=(12,4));ttk.Entry(toolbar,textvariable=self.count,width=4).pack(side='left')
        ttk.Checkbutton(toolbar,text='AI视觉评分',variable=self.ai,style='Card.TCheckbutton').pack(side='left',padx=12)
        self.scan_btn=ttk.Button(toolbar,text='分析高光',style='Accent.TButton',command=self.scan);self.scan_btn.pack(side='right')
        self.files_label=ttk.Label(self,text='未选择视频',foreground=theme.MUTED);self.files_label.pack(fill='x',pady=8)
        row=ttk.Frame(self);row.pack(fill='x')
        ttk.Label(row,text='工作与输出目录').pack(side='left')
        ttk.Entry(row,textvariable=self.output).pack(side='left',fill='x',expand=True,padx=8)
        ttk.Button(row,text='选择目录',command=self.choose_output).pack(side='left')
        projects=ttk.Frame(self);projects.pack(fill='x',pady=(8,0))
        self.save_btn=ttk.Button(projects,text='保存剪辑项目',command=self.save_project);self.save_btn.pack(side='left')
        self.load_btn=ttk.Button(projects,text='载入剪辑项目',command=self.load_project);self.load_btn.pack(side='left',padx=6)
        ttk.Label(projects,text='保存候选、顺序和入出点，下次可继续编辑。',foreground=theme.MUTED).pack(side='left',padx=6)
        panes=ttk.Panedwindow(self,orient='horizontal');panes.pack(fill='both',expand=True,pady=12)
        left=ttk.Frame(panes);right=ttk.Frame(panes);panes.add(left,weight=3);panes.add(right,weight=2)
        ttk.Label(left,text='候选片段 · 按综合分排序',style='PageSection.TLabel').pack(anchor='w')
        self.tree=ttk.Treeview(left,columns=('time','score'),show='tree headings',height=8,selectmode='browse')
        self.tree.heading('#0',text='源视频');self.tree.heading('time',text='入点—出点');self.tree.heading('score',text='评分')
        self.tree.column('#0',width=175);self.tree.column('time',width=135);self.tree.column('score',width=65)
        self.tree.pack(fill='both',expand=True,pady=6);self.tree.bind('<<TreeviewSelect>>',self.select)
        self.reason=ttk.Label(left,text='',wraplength=460);self.reason.pack(fill='x')
        edit=ttk.Frame(left);edit.pack(fill='x',pady=8)
        for label,var in [('入点（秒）',self.start_var),('出点（秒）',self.end_var)]:
            ttk.Label(edit,text=label).pack(side='left');ttk.Entry(edit,textvariable=var,width=7).pack(side='left',padx=(4,10))
        bar=ttk.Frame(left);bar.pack(fill='x')
        ttk.Button(bar,text='预览（无声）',command=self.preview).pack(side='left')
        ttk.Button(bar,text='加为钩子',command=lambda:self.add('hook')).pack(side='left',padx=5)
        ttk.Button(bar,text='加为主体',command=lambda:self.add('body')).pack(side='left')
        batch=ttk.Frame(left);batch.pack(fill='x',pady=(8,0))
        ttk.Label(batch,text='导出前').pack(side='left');ttk.Entry(batch,textvariable=self.top_n,width=3).pack(side='left',padx=4)
        self.batch_btn=ttk.Button(batch,text='个候选与封面',command=self.export_candidates);self.batch_btn.pack(side='left')
        self.history_btn=ttk.Button(batch,text='导出历史',command=self.history);self.history_btn.pack(side='left',padx=6)
        self.preview_label=ttk.Label(left,anchor='center');self.preview_label.pack(fill='x',pady=8)
        ttk.Label(right,text='成片编排 · 按列表顺序导出',style='PageSection.TLabel').pack(anchor='w')
        self.queue_box=tk.Listbox(right,height=10);self.queue_box.pack(fill='both',expand=True,pady=6)
        self.queue_box.bind('<<ListboxSelect>>',self.select_queue)
        controls=ttk.Frame(right);controls.pack(fill='x')
        ttk.Button(controls,text='上移',command=lambda:self.move(-1)).pack(side='left')
        ttk.Button(controls,text='下移',command=lambda:self.move(1)).pack(side='left',padx=4)
        ttk.Button(controls,text='移除',command=self.remove).pack(side='left')
        ttk.Button(controls,text='更新入出点',command=self.update_range).pack(side='left',padx=4)
        ttk.Label(right,text='加入时“钩子”默认取候选前3秒；可调整时间。原声保留，合并时同步裁剪音画。',foreground=theme.MUTED,wraplength=330).pack(fill='x',pady=10)
        self.export_btn=ttk.Button(right,text='导出编排成片',style='Accent.TButton',command=self.export);self.export_btn.pack(fill='x')
        foot=ttk.Frame(self);foot.pack(fill='x')
        self.retry_btn=ttk.Button(foot,text='重试失败步骤',command=self.retry,style='Repair.TButton')
        ttk.Button(foot,text='停止',command=self.stop_event.set).pack(side='left')
        ttk.Label(foot,textvariable=self.status).pack(side='left',padx=12)
        self.log=tk.Text(self,height=5,state='disabled',wrap='word');self.log.pack(fill='x',pady=(8,0));configure_log(self.log)
        self.timer=self.after(100,self.poll)

    def choose(self):
        if self.running:return
        paths=filedialog.askopenfilenames(parent=self,title='选择视频',filetypes=[('视频','*.mp4 *.mov *.mkv *.avi *.webm')])
        self.files=list(dict.fromkeys(self.files+[Path(p).resolve() for p in paths]))
        self.files_label.configure(text=f'已选择 {len(self.files)} 个视频：'+ '、'.join(p.name for p in self.files[:3]))
        if self.files and not self.output.get():self.output.set(str(self.files[0].parent/'高光剪辑'))

    def clear(self):
        if self.running:return
        self.files=[];self.candidates=[];self.tree.delete(*self.tree.get_children());self.files_label.configure(text='未选择视频')

    def choose_output(self):
        value=filedialog.askdirectory(parent=self)
        if value and not self.running:self.output.set(value)

    def save_project(self):
        if self.running:return
        path=filedialog.asksaveasfilename(parent=self,title='保存高光剪辑项目',initialdir=self.output.get() or None,initialfile='高光剪辑项目.json',defaultextension='.json',filetypes=[('剪辑项目','*.json')])
        if not path:return
        try:
            highlight.save_project(path,self.candidates,self.timeline,seconds=float(self.seconds.get()),count=int(self.count.get()),use_ai=self.ai.get())
            self.status.set('剪辑项目已保存：'+Path(path).name)
        except Exception as error:messagebox.showerror('保存失败',str(error),parent=self)

    def load_project(self):
        if self.running:return
        path=filedialog.askopenfilename(parent=self,title='载入高光剪辑项目',filetypes=[('剪辑项目','*.json')])
        if not path:return
        if (self.candidates or self.timeline) and not messagebox.askyesno('载入剪辑项目','载入后将替换当前候选和编排，是否继续？',parent=self):return
        try:
            data=highlight.load_project(path)
            self.player.stop();self.candidates=data['candidates'];self.timeline=data['timeline']
            self.files=list(dict.fromkeys(Path(r['source']) for r in self.candidates+self.timeline))
            self.seconds.set(str(data['settings']['seconds']));self.count.set(str(data['settings']['count']));self.ai.set(data['settings']['useAI'])
            self.output.set(str(Path(path).resolve().parent));self.refresh_candidates();self.refresh_queue()
            self.files_label.configure(text=f'项目中有 {len(self.files)} 个源视频')
            self.last_action=None;self.retry_btn.pack_forget()
            self.status.set(f'剪辑项目已载入：{len(self.timeline)} 段；导出时重新核对源文件指纹。')
            if data['missing']:self.status.set(f'项目已载入，但有 {len(data["missing"])} 个源视频缺失，请恢复至原位置后导出。')
        except Exception as error:messagebox.showerror('载入失败',str(error),parent=self)

    def refresh_candidates(self):
        self.tree.delete(*self.tree.get_children())
        for i,row in enumerate(self.candidates):self.tree.insert('', 'end',iid=str(i),text=Path(row['source']).name,values=(f'{row["start"]:.1f}—{row["end"]:.1f}',row['score']))

    def emit(self,*args):self.events.put(('log',str(args[-1])))
    def progress(self,text,value=None):self.events.put(('status',text+(f' {value}%' if value is not None else '')))

    def start(self,action):
        if self.running:return
        self.player.stop();self.running=True;self.stop_event.clear();self.last_action=action;self.retry_btn.pack_forget()
        for button in (self.scan_btn,self.export_btn,self.add_btn,self.clear_btn,self.save_btn,self.load_btn,self.batch_btn,self.history_btn):button.configure(state='disabled')
        def worker():
            try:action();self.events.put(('done',True))
            except ProcessingCancelled:self.events.put(('log','已停止；已完成素材保留，可继续导出'));self.events.put(('done',False))
            except Exception as error:self.events.put(('log',f'处理失败 — {type(error).__name__}：{error}'));self.events.put(('done',False))
        self._worker=threading.Thread(target=worker,daemon=True);self._worker.start()

    def scan(self):
        try:
            seconds=float(self.seconds.get());count=int(self.count.get());out=Path(self.output.get().strip())
            if not self.output.get().strip() or not self.files:raise ValueError('请先选择视频和输出目录')
            if not 2<=seconds<=60 or not 1<=count<=20:raise ValueError('时长为2～60秒，候选数为1～20')
        except ValueError as error:messagebox.showwarning('参数有误',str(error),parent=self);return
        files=list(self.files);use_ai=self.ai.get()
        def action():
            results=[];failed=[]
            for path in files:
                if self.stop_event.is_set():raise ProcessingCancelled()
                try:results+=highlight.analyze(path,out/'.highlight-cache',seconds,count,use_ai=use_ai,stop=self.stop_event.is_set,log=self.emit,progress=self.progress)
                except ProcessingCancelled:raise
                except Exception as error:failed.append(path);self.emit(f'{path.name} 分析失败 — {error}；继续其他素材')
            self.events.put(('candidates',results))
            if failed:raise ValueError(f'{len(failed)} 个视频分析失败，其余候选已保留；再次分析会复用成功缓存')
        self.start(action)

    def selected(self):
        ids=self.tree.selection()
        if not ids:return None
        return self.candidates[int(ids[0])]

    def select(self,event=None):
        item=self.selected()
        if not item:return
        self.start_var.set(f'{item["start"]:.3f}');self.end_var.set(f'{item["end"]:.3f}')
        self.reason.configure(text=item['reason']+' · '+item['scoreSource'])

    def ranged(self,item):
        result=copy.deepcopy(item);result.update(start=float(self.start_var.get()),end=float(self.end_var.get()))
        highlight.validate_items([result]);return result

    def preview(self):
        if self.running:return
        item=self.selected()
        if item:
            try:
                row=self.ranged(item);self.player.play(Path(row['source']),row['fingerprint'],int(row['start']*1000),int(row['end']*1000))
            except Exception as error:messagebox.showwarning('预览失败',str(error),parent=self)

    def add(self,role):
        if self.running:return
        item=self.selected()
        if item:
            try:
                row=self.ranged(item);row['role']=role
                if role=='hook':row['end']=min(row['end'],row['start']+3)
                self.timeline.append(row);self.refresh_queue()
            except Exception as error:messagebox.showwarning('入出点有误',str(error),parent=self)

    def refresh_queue(self):
        self.queue_box.delete(0,'end')
        for row in self.timeline:self.queue_box.insert('end',f'{"钩子" if row["role"]=="hook" else "主体"} · {Path(row["source"]).name} · {row["start"]:.2f}–{row["end"]:.2f}s')

    def select_queue(self,event=None):
        selected=self.queue_box.curselection()
        if selected:
            item=self.timeline[selected[0]];self.start_var.set(str(item['start']));self.end_var.set(str(item['end']))

    def update_range(self):
        selected=self.queue_box.curselection()
        if not selected or self.running:return
        try:self.timeline[selected[0]]=self.ranged(self.timeline[selected[0]]);self.refresh_queue()
        except Exception as error:messagebox.showwarning('入出点有误',str(error),parent=self)

    def move(self,offset):
        selected=self.queue_box.curselection()
        if not selected or self.running:return
        i=selected[0];j=i+offset
        if 0<=j<len(self.timeline):self.timeline[i],self.timeline[j]=self.timeline[j],self.timeline[i];self.refresh_queue();self.queue_box.selection_set(j)

    def remove(self):
        selected=self.queue_box.curselection()
        if selected and not self.running:self.timeline.pop(selected[0]);self.refresh_queue()

    def export(self):
        if self.running:return
        try:items=copy.deepcopy(self.timeline);highlight.validate_items(items)
        except ValueError as error:messagebox.showwarning('编排有误',str(error),parent=self);return
        target=filedialog.asksaveasfilename(parent=self,initialdir=self.output.get(),initialfile='钩子成片.mp4',defaultextension='.mp4')
        if target:self.start(lambda:highlight.export_timeline(items,Path(target),self.stop_event.is_set,self.emit,self.progress))

    def export_candidates(self):
        if self.running:return
        try:
            count=int(self.top_n.get())
            if not 1<=count<=20:raise ValueError('批量导出数量为1～20')
            if not self.candidates or not self.output.get().strip():raise ValueError('请先分析候选并选择输出目录')
            items=copy.deepcopy(self.candidates[:count]);folder=Path(self.output.get())/'高光候选'
        except ValueError as error:messagebox.showwarning('参数有误',str(error),parent=self);return
        self.start(lambda:highlight.export_candidates(items,folder,self.stop_event.is_set,self.emit,self.progress))

    def history(self):
        if self.running:return
        try:
            if not self.output.get().strip():raise ValueError('请先选择工作与输出目录')
            base=Path(self.output.get());rows=[]
            for folder in (base,base/'高光候选'):
                rows.extend((folder,row) for row in highlight.export_history(folder))
            rows.sort(key=lambda item:item[1].get('createdAt',0),reverse=True)
        except Exception as error:messagebox.showerror('读取历史失败',str(error),parent=self);return
        window=tk.Toplevel(self);window.title('高光导出历史');window.geometry('760x400')
        tree=ttk.Treeview(window,columns=('segments','seconds','state'),show='tree headings');tree.pack(fill='both',expand=True,padx=16,pady=16)
        tree.heading('#0',text='导出文件');tree.heading('segments',text='片段数');tree.heading('seconds',text='时长（秒）');tree.heading('state',text='文件状态')
        tree.column('#0',width=320)
        for key in ('segments','seconds','state'):tree.column(key,width=100)
        for i,(folder,row) in enumerate(rows):
            tree.insert('', 'end',iid=str(i),text=row.get('file',''),values=(row.get('segments',''),round(row.get('duration',0),2),'存在' if (folder/row.get('file','')).is_file() else '已移走'))
        def restore():
            selected=tree.selection()
            if not selected:return
            folder,row=rows[int(selected[0])]
            try:
                import json
                timeline_path=(folder/row['timeline']).resolve()
                if timeline_path.parent!=folder.resolve():raise ValueError('历史编排路径无效')
                data=json.loads(timeline_path.read_text(encoding='utf-8'))
                items=highlight._project_rows(data.get('items',[]),folder,100)
                if not items:raise ValueError('历史中没有编排记录')
                self.timeline=items;self.refresh_queue();self.status.set('已从导出历史恢复编排，导出前将重新校验源视频。');window.destroy()
            except Exception as error:messagebox.showerror('恢复编排失败',str(error),parent=window)
        ttk.Button(window,text='恢复所选成片编排',command=restore).pack(pady=(0,16))

    def retry(self):
        if self.last_action:self.start(self.last_action)

    def poll(self):
        if self.closed:return
        while True:
            try:kind,value=self.events.get_nowait()
            except queue.Empty:break
            if kind=='log':self.log.configure(state='normal');self.log.insert('end',value+'\n',log_tags(value));self.log.see('end');self.log.configure(state='disabled')
            elif kind=='status':self.status.set(value)
            elif kind=='candidates':
                self.candidates=value;self.refresh_candidates()
            elif kind=='done':
                self.running=False;self.status.set('已完成' if value else '有未完成项，可重试')
                for button in (self.scan_btn,self.export_btn,self.add_btn,self.clear_btn,self.save_btn,self.load_btn,self.batch_btn,self.history_btn):button.configure(state='normal')
                if not value:self.retry_btn.pack(side='right')
        try:
            while True:
                token,kind,value=self.player.frames.get_nowait()
                if token!=self.player.generation:continue
                if kind=='frame':self.preview_label.photo=ImageTk.PhotoImage(value);self.preview_label.configure(image=self.preview_label.photo)
                elif kind=='error':self.status.set(value)
        except queue.Empty:pass
        self.timer=self.after(100,self.poll)

    def shutdown(self):
        self.closed=True;self.stop_event.set();self.player.stop()
        if self.timer:self.after_cancel(self.timer)

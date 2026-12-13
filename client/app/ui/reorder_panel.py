"""Review, manually adjust and explicitly confirm an episode reorder plan."""
import copy
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog,messagebox,ttk
from .. import reorder
from ..dedup.processor import ProcessingCancelled
from .log_style import configure_log,log_tags
from . import theme


class ReorderPanel(ttk.Frame):
    def __init__(self,master):
        super().__init__(master,padding=(24,20));self.plan=None;self.running=False;self.closed=False;self.events=queue.Queue();self.stop_event=threading.Event();self.worker=None;self.last_action=None
        self.folder=tk.StringVar();self.status=tk.StringVar(value='先读取已交付作品，AI建议需人工查看和确认后才会导出。')
        ttk.Label(self,text='剧情按集重排',style='Title.TLabel').pack(anchor='w')
        ttk.Label(self,text='根据已有剧情资料建议集序，也可人工排序。不会直接改动原片；新顺序导出为独立成片并保留原声。',foreground=theme.MUTED,wraplength=850).pack(anchor='w',pady=(6,14))
        self.controls=[]
        row=ttk.Frame(self);row.pack(fill='x')
        self.entry=ttk.Entry(row,textvariable=self.folder);self.entry.pack(side='left',fill='x',expand=True);self.controls.append(self.entry)
        self.button(row,'选择作品目录',self.choose).pack(side='left',padx=8);self.button(row,'读取分集',self.load).pack(side='left')
        bar=ttk.Frame(self);bar.pack(fill='x',pady=10)
        self.button(bar,'AI建议集序',self.suggest,True).pack(side='left')
        self.button(bar,'保存重排方案',self.save).pack(side='left',padx=8);self.button(bar,'载入重排方案',self.load_saved).pack(side='left')
        self.table=ttk.Treeview(self,columns=('old','duration','reason'),show='tree headings',height=10,selectmode='browse')
        for key,label,width in [('#0','新顺序',90),('old','原集号',90),('duration','时长（秒）',130),('reason','已有剧情 / 调整理由',500)]:
            self.table.heading(key,text=label);self.table.column(key,width=width,stretch=key=='reason')
        self.table.pack(fill='both',expand=True);self.table.bind('<<TreeviewSelect>>',self.detail)
        edits=ttk.Frame(self);edits.pack(fill='x',pady=10)
        self.button(edits,'上移',lambda:self.move(-1)).pack(side='left');self.button(edits,'下移',lambda:self.move(1)).pack(side='left',padx=8)
        self.button(edits,'恢复原集序',self.reset).pack(side='left');self.button(edits,'清除AI建议依赖',self.clear_dependencies).pack(side='left',padx=8)
        self.reason=ttk.Label(self,text='',wraplength=850,foreground=theme.MUTED);self.reason.pack(fill='x',pady=6)
        actions=ttk.Frame(self);actions.pack(fill='x')
        self.button(actions,'确认集序并导出',self.export,True).pack(side='left')
        self.retry_btn=ttk.Button(actions,text='重试未完成操作',style='Repair.TButton',command=self.retry)
        self.stop_btn=ttk.Button(actions,text='停止',command=self.stop_event.set,state='disabled');self.stop_btn.pack(side='left',padx=8)
        ttk.Label(self,textvariable=self.status,wraplength=850).pack(fill='x',pady=8)
        from tkinter.scrolledtext import ScrolledText
        self.log=ScrolledText(self,height=5,state='disabled',wrap='word');configure_log(self.log);self.log.pack(fill='both',expand=True)
        self.timer=self.after(150,self.poll)

    def button(self,parent,text,command,accent=False):
        button=ttk.Button(parent,text=text,command=command,style='Accent.TButton' if accent else 'TButton');self.controls.append(button);return button

    def choose(self):
        folder=filedialog.askdirectory(parent=self,title='选择已交付作品目录')
        if folder:self.folder.set(folder);self.load()

    def load(self):
        path=Path(self.folder.get())
        if not path.is_dir():messagebox.showwarning('读取作品','请选择现有作品目录。',parent=self);return
        self.start(lambda:reorder.build_plan(path,self.stop_event.is_set,self.emit))

    def refresh(self,selected=None):
        self.table.delete(*self.table.get_children())
        if not self.plan:return
        sources={item['episode']:item for item in self.plan['sources']}
        for n,old in enumerate(self.plan['order'],1):
            item=sources[old];reason=self.plan.get('reasons',{}).get(str(old)) or item.get('summary') or '暂无剧情资料，可人工排序'
            self.table.insert('','end',iid=str(old),text=str(n),values=(old,f"{item['duration']:.1f}",reason.replace('\n',' ')[:160]))
        if selected is not None and self.table.exists(str(selected)):self.table.selection_set(str(selected));self.table.see(str(selected))
        self.detail()

    def detail(self,event=None):
        rows=self.table.selection()
        if not rows or not self.plan:return
        n=int(rows[0]);item=next(s for s in self.plan['sources'] if s['episode']==n)
        reason=self.plan.get('reasons',{}).get(str(n),'无AI调整理由，当前为人工方案。')
        deps=[f"第{d['before']}集 → 第{d['after']}集：{d.get('reason','')}" for d in self.plan.get('dependencies',[]) if n in (d['before'],d['after'])]
        self.reason.configure(text=f'原第{n}集：{reason}\n'+ ('；'.join(deps)[:1200] if deps else '无已记录剧情依赖。'))

    def move(self,delta):
        if self.running or not self.plan or not self.table.selection():return
        old=int(self.table.selection()[0]);i=self.plan['order'].index(old);j=i+delta
        if 0<=j<len(self.plan['order']):
            self.plan['order'][i],self.plan['order'][j]=self.plan['order'][j],self.plan['order'][i];self.plan['origin']='manual-edited';self.refresh(old)

    def reset(self):
        if not self.plan:return
        self.plan['order']=sorted(s['episode'] for s in self.plan['sources']);self.plan['dependencies']=[];self.plan['reasons']={};self.plan['origin']='manual';self.refresh()

    def clear_dependencies(self):
        if self.plan and messagebox.askyesno('清除建议依赖','清除后将按你手工确定的顺序导出，请自行复核剧情连续性。是否继续？',parent=self):
            self.plan['dependencies']=[];self.plan['origin']='manual-edited';self.refresh()

    def suggest(self):
        if not self.plan:return
        plan=copy.deepcopy(self.plan);self.start(lambda:reorder.suggest(plan,self.stop_event.is_set,self.emit))

    def save(self):
        if not self.plan:return
        path=filedialog.asksaveasfilename(parent=self,initialfile='剧情重排方案.json',defaultextension='.json')
        if path:
            try:reorder.save_plan(path,self.plan);self.status.set('重排方案已保存。')
            except Exception as error:messagebox.showerror('保存失败',str(error),parent=self)

    def load_saved(self):
        path=filedialog.askopenfilename(parent=self,filetypes=[('重排方案','*.json')])
        if path:
            try:self.plan=reorder.load_plan(path);self.folder.set(self.plan.get('project',''));self.refresh();self.status.set('方案已载入，导出前会再次核对源视频指纹。')
            except Exception as error:messagebox.showerror('载入失败',str(error),parent=self)

    def export(self):
        if not self.plan:return
        try:reorder.validate(self.plan)
        except Exception as error:messagebox.showwarning('集序有误',str(error),parent=self);return
        order=' → '.join(str(n) for n in self.plan['order'])
        if not messagebox.askyesno('确认集序',f'将按以下原集号顺序生成独立MP4：\n{order[:1200]}\n\n不会删减各集内容。已查看剧情依赖并确认此顺序？',parent=self):return
        path=filedialog.asksaveasfilename(parent=self,initialdir=self.folder.get(),initialfile='剧情重排成片.mp4',defaultextension='.mp4')
        if path:
            plan=copy.deepcopy(self.plan)
            self.start(lambda:reorder.export(plan,Path(path),confirmed=True,stop=self.stop_event.is_set,log=self.emit,progress=lambda stage,p:self.events.put(('status',stage))))

    def emit(self,channel,message):self.events.put(('log',message))

    def start(self,action):
        if self.running:return
        self.running=True;self.last_action=action;self.stop_event.clear();self.retry_btn.pack_forget();self.stop_btn.configure(state='normal');self.status.set('正在处理…')
        for control in self.controls:control.configure(state='disabled')
        def worker():
            try:self.events.put(('result',action()))
            except ProcessingCancelled:self.events.put(('error','已停止，原方案和已有视频保留。'))
            except Exception as error:self.events.put(('error',f'{type(error).__name__}：{error}'))
            finally:self.events.put(('done',None))
        self.worker=threading.Thread(target=worker,daemon=True,name='episode-reorder');self.worker.start()

    def retry(self):
        if self.last_action:self.start(self.last_action)

    def poll(self):
        if self.closed:return
        try:
            while True:
                kind,value=self.events.get_nowait()
                if kind=='done':
                    self.running=False;self.stop_btn.configure(state='disabled')
                    for control in self.controls:control.configure(state='normal')
                elif kind=='result':
                    if isinstance(value,dict):self.plan=value;self.refresh();self.status.set(f"已准备 {len(value['order'])} 集方案，请人工查看并确认顺序。")
                    else:self.status.set(f'重排成片已交付：{value}')
                elif kind=='status':self.status.set(value)
                else:
                    self.log.configure(state='normal');self.log.insert('end',value+'\n',log_tags(value));self.log.see('end');self.log.configure(state='disabled')
                    if kind=='error':self.status.set(value+'；原方案保留。');self.retry_btn.pack(side='left',padx=8)
        except queue.Empty:pass
        self.timer=self.after(150,self.poll)

    def shutdown(self):
        self.closed=True;self.stop_event.set()
        if self.timer:self.after_cancel(self.timer)

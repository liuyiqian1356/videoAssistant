"""Task history view. Workers report through SQLite; Tk stays on its own thread."""
import datetime
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from .. import task_center
from ..delivery_repair import Journal
from .log_style import configure_log, log_tags
from . import theme


class TaskCenterPanel(ttk.Frame):
    def __init__(self, master, on_new=lambda:None, registry=None):
        super().__init__(master, padding=(24, 18))
        self.registry=registry or task_center.default_registry()
        self._closed=False;self._refresh_timer=None;self._timer=None;self._worker=None;self._stop=threading.Event();self._events=queue.Queue();self._active=None;self._active_batch=None;self._shown_log=None
        self.search=tk.StringVar();self.filter=tk.StringVar(value='全部');self.status=tk.StringVar(value='选择作品查看步骤、交付目录和历史日志。')
        ttk.Label(self,text='项目与任务中心',style='Title.TLabel').pack(anchor='w')
        ttk.Label(self,text='中断后可继续；只复用校验通过的交付。旧作品可导入记录并修复失败项。',foreground=theme.MUTED).pack(anchor='w',pady=(6,14))
        top=ttk.Frame(self);top.pack(fill='x')
        ttk.Entry(top,textvariable=self.search,width=24).pack(side='left',padx=(0,8))
        ttk.Combobox(top,textvariable=self.filter,values=['全部',*task_center.STATES.values()],state='readonly',width=12).pack(side='left')
        ttk.Button(top,text='查询',command=self.refresh).pack(side='left',padx=8)
        ttk.Button(top,text='导入历史交付',command=self.import_history).pack(side='right')
        ttk.Button(top,text='新建交付',style='Accent.TButton',command=on_new).pack(side='right',padx=8)
        self.search.trace_add('write',lambda *_:self.refresh());self.filter.trace_add('write',lambda *_:self.refresh())
        table_host=ttk.Frame(self);table_host.pack(fill='both',expand=True,pady=(12,8))
        self.table=ttk.Treeview(table_host,columns=('title','status','stage','time'),show='headings',height=4,selectmode='browse')
        for key,label,width in [('title','作品',190),('status','状态',85),('stage','当前阶段',340),('time','最近更新',145)]:
            self.table.heading(key,text=label);self.table.column(key,width=width,minwidth=60,stretch=key in ('title','stage'))
        scroll=ttk.Scrollbar(table_host,orient='vertical',command=self.table.yview);scroll.pack(side='right',fill='y');self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(fill='both',expand=True);self.table.bind('<<TreeviewSelect>>',lambda _:self.detail())
        actions=ttk.Frame(self);actions.pack(fill='x')
        self.resume_btn=ttk.Button(actions,text='继续未完成内容',style='Accent.TButton',command=lambda:self.start('resume'));self.resume_btn.pack(side='left')
        self.repair_btn=ttk.Button(actions,text='修复失败步骤',style='Repair.TButton',command=lambda:self.start('repair'));self.repair_btn.pack(side='left',padx=8)
        self.episode_btn=ttk.Button(actions,text='指定集数重跑…',command=self.rerun_episode);self.episode_btn.pack(side='left',padx=(0,8))
        self.stop_btn=ttk.Button(actions,text='停止所选任务',command=self.stop);self.stop_btn.pack(side='left')
        self.open_btn=ttk.Button(actions,text='打开交付目录',command=self.open_output);self.open_btn.pack(side='right')
        batch_actions=ttk.Frame(self);batch_actions.pack(fill='x',pady=(8,0))
        self.batch_btn=ttk.Button(batch_actions,text='继续该作品所在整批队列',command=self.start_batch);self.batch_btn.pack(side='left')
        self.batch_stop_btn=ttk.Button(batch_actions,text='停止所在整批队列',command=self.stop_batch);self.batch_stop_btn.pack(side='left',padx=8)
        ttk.Label(self,textvariable=self.status,foreground=theme.MUTED,wraplength=900).pack(fill='x',pady=8)
        step_host=ttk.Frame(self);step_host.pack(fill='x')
        self.steps=ttk.Treeview(step_host,columns=('state','label','reason'),show='headings',height=3)
        for key,label,width in [('state','步骤状态',90),('label','交付步骤',220),('reason','原因',500)]:
            self.steps.heading(key,text=label);self.steps.column(key,width=width,stretch=key=='reason')
        self.steps.tag_configure('failed',foreground='#c62828');self.steps.tag_configure('complete',foreground='#16834b')
        step_scroll=ttk.Scrollbar(step_host,orient='vertical',command=self.steps.yview);step_scroll.pack(side='right',fill='y');self.steps.configure(yscrollcommand=step_scroll.set)
        self.steps.pack(fill='x')
        ttk.Label(self,text='历史日志（最近 500 条）',foreground=theme.MUTED).pack(anchor='w',pady=(10,4))
        from tkinter.scrolledtext import ScrolledText
        self.log=ScrolledText(self,height=6,wrap='word',font=('TkDefaultFont',10),state='disabled');configure_log(self.log);self.log.pack(fill='both',expand=True)
        self.refresh();self._timer=self.after(1200,self.poll)
        self.bind('<Destroy>',lambda event:self.shutdown() if event.widget is self else None,add='+')

    def selected(self):
        rows=self.table.selection();return rows[0] if rows else None

    def _refresh_later(self):
        self._refresh_timer=None
        if not self._closed:self.refresh()

    def refresh(self):
        if self._closed:return
        selected=self.selected();status=next((k for k,v in task_center.STATES.items() if v==self.filter.get()),'')
        try:rows=self.registry.list(self.search.get(),status)
        except Exception as error:self.status.set(f'任务记录读取失败：{error}');return
        ids={r['id'] for r in rows}
        for old in self.table.get_children():
            if old not in ids:self.table.delete(old)
        for i,row in enumerate(rows):
            at=datetime.datetime.fromtimestamp(row['updated']).strftime('%m-%d %H:%M:%S')
            stage=row['stage']+(f" · {row['percent']:.0f}%" if row['percent'] is not None else '')
            values=(row['title'],task_center.STATES[row['status']],stage,at)
            if self.table.exists(row['id']):self.table.item(row['id'],values=values);self.table.move(row['id'],'',i)
            else:self.table.insert('','end',iid=row['id'],values=values)
        if selected in ids and self.table.selection()!=(selected,):self.table.selection_set(selected)
        elif selected not in ids and rows:self.table.selection_set(rows[0]['id'])
        self.detail()

    def detail(self):
        task=self.selected()
        if not task:
            self.steps.delete(*self.steps.get_children());self._shown_log=None
            self.log.configure(state='normal');self.log.delete('1.0','end');self.log.configure(state='disabled')
            for button in (self.resume_btn,self.repair_btn,self.episode_btn,self.stop_btn,self.open_btn,self.batch_btn,self.batch_stop_btn):button.configure(state='disabled')
            self.status.set('没有匹配的任务，可新建交付或导入历史目录。');return
        self.open_btn.configure(state='normal')
        data=self.registry.get(task);active=data['status'] in task_center.ACTIVE;local_busy=bool(self._worker and self._worker.is_alive());steps=[]
        batch=None
        if data.get('batch_id'):
            from .. import batch_queue
            batch=batch_queue.get(data['batch_id'],registry=self.registry)
        batch_active=bool(batch and batch['status'] in task_center.ACTIVE)
        active=active or batch_active
        self.batch_btn.configure(state='normal' if batch and not local_busy and not batch_active and any(t['status']!='complete' for t in batch['tasks']) else 'disabled')
        self.batch_stop_btn.configure(state='normal' if batch_active else 'disabled')
        if data['journal']:
            try:steps=list(Journal(data['journal']).data['steps'].values())
            except Exception as error:self.status.set(f'交付记录不可读：{error}')
        self.steps.delete(*self.steps.get_children())
        for step in steps:self.steps.insert('','end',values=({'complete':'已完成','failed':'待修复','running':'执行中/曾中断'}.get(step['status'],step['status']),step['label'],step.get('error','')),tags=(step['status'],))
        self.resume_btn.configure(text='校验交付并补全' if data['status']=='complete' else '继续未完成内容',state='normal' if not active and not local_busy and not data['imported'] else 'disabled')
        self.repair_btn.configure(state='normal' if not active and not local_busy and any(s['status']=='failed' for s in steps) else 'disabled')
        self.episode_btn.configure(state='normal' if not active and not local_busy and data['journal'] and not data['imported'] else 'disabled')
        self.stop_btn.configure(state='normal' if active else 'disabled')
        self.status.set(f"输入：{data['source']}\n交付：{Path(data['journal']).parent if data['journal'] else data['output']} · 已执行 {data['attempt']} 次")
        if batch:
            remaining=sum(t['status']!='complete' for t in batch['tasks'])
            self.status.set(self.status.get()+f"\n整批：第{data['batch_order']}/{len(batch['tasks'])}个作品 · 尚未完成{remaining}个 · {task_center.STATES.get(batch['status'],batch['status'])}")
        logs=self.registry.logs(task)
        signature=(task,logs[-1]['id'] if logs else None)
        if signature==self._shown_log:return
        self._shown_log=signature
        self.log.configure(state='normal');self.log.delete('1.0','end')
        for row in logs:
            line=datetime.datetime.fromtimestamp(row['at']).strftime('[%H:%M:%S] ')+row['message']+'\n'
            self.log.insert('end',line,log_tags(line))
        self.log.see('end');self.log.configure(state='disabled')

    def rerun_episode(self):
        task=self.selected()
        if not task or (self._worker and self._worker.is_alive()):return
        from .episode_rerun_dialog import choose_episode
        try:
            data=self.registry.get(task);result=choose_episode(self,Journal(data['journal']))
        except Exception as error:messagebox.showerror('无法逐集重跑',str(error),parent=self);return
        if result:self.start('episode',episode=result[0],episode_options=result[1])

    def start(self,kind,**options):
        task=self.selected()
        if not task or (self._worker and self._worker.is_alive()):return
        self._stop.clear();self._active=task
        def worker():
            try:task_center.execute(task,should_stop=self._stop.is_set,registry=self.registry,kind=kind,**options)
            except Exception as error:self._events.put(str(error))
            finally:self._events.put(None)
        self._worker=threading.Thread(target=worker,daemon=True,name='task-center');self._worker.start();self._refresh_timer=self.after(100,self._refresh_later)

    def stop(self):
        task=self.selected()
        if task:self.registry.cancel(task);self.refresh()

    def start_batch(self):
        task=self.selected()
        if not task or (self._worker and self._worker.is_alive()):return
        batch=self.registry.get(task).get('batch_id')
        if not batch:return
        from .. import batch_queue
        self._stop.clear();self._active_batch=batch
        def worker():
            try:batch_queue.run(batch,registry=self.registry,should_stop=self._stop.is_set)
            except Exception as error:self._events.put(str(error))
            finally:self._events.put(None)
        self._worker=threading.Thread(target=worker,daemon=True,name='batch-queue');self._worker.start();self._refresh_timer=self.after(100,self._refresh_later)

    def stop_batch(self):
        task=self.selected()
        if task:
            from .. import batch_queue
            batch=self.registry.get(task).get('batch_id')
            if batch:batch_queue.cancel(batch,registry=self.registry);self.refresh()

    def import_history(self):
        folder=filedialog.askdirectory(parent=self,title='选择作品交付目录或它的上一级')
        if not folder:return
        try:
            count,errors=self.registry.import_folder(folder)
            messagebox.showinfo('导入历史',f'新增 {count} 个作品记录。'+ ('\n'+ '\n'.join(errors[:6]) if errors else ''),parent=self)
        except Exception as error:messagebox.showerror('导入失败',str(error),parent=self)
        self.refresh()

    def open_output(self):
        task=self.selected()
        if not task:return
        data=self.registry.get(task);path=Path(data['journal']).parent if data['journal'] else Path(data['output'])
        if not path.is_dir():messagebox.showinfo('交付目录','目录尚未创建。',parent=self);return
        import os, subprocess, sys
        from ..process_utils import hidden_process_options
        if sys.platform=='win32':os.startfile(str(path.resolve()))
        else:subprocess.Popen(['open' if sys.platform=='darwin' else 'xdg-open',str(path.resolve())],**hidden_process_options())

    def poll(self):
        if self._timer:self.after_cancel(self._timer);self._timer=None
        if self._closed:return
        while not self._events.empty():
            error=self._events.get_nowait()
            if error:messagebox.showerror('任务未完成',error,parent=self)
            else:self._active=None;self._active_batch=None
        self.refresh();self._timer=self.after(1200,self.poll)

    def shutdown(self):
        if self._closed:return
        if self._refresh_timer:self.after_cancel(self._refresh_timer);self._refresh_timer=None
        self._closed=True;self._stop.set()
        if self._active:self.registry.cancel(self._active)
        if self._active_batch:
            from .. import batch_queue
            batch_queue.cancel(self._active_batch,registry=self.registry)
        if self._timer:self.after_cancel(self._timer)

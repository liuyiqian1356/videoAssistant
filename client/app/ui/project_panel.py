"""Native project editor; all model and export work stays off the Tk thread."""
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from PIL import Image,ImageTk,ImageOps

from .. import project_store, asset_library
from ..project_preview import ShotPlayer, source_path
from ..delivery_repair import Journal
from .log_style import configure_log,log_tags


class ProjectPanel(ttk.Frame):
    def __init__(self,master):
        super().__init__(master,padding=22)
        self.folder=tk.StringVar();self.episode_var=tk.StringVar();self.status=tk.StringVar(value='选择已生成工程图或演示视频的作品输出目录。')
        self.output_dir=None;self.root_path=None;self.episodes=[];self.current=None;self.photo=None
        self.player=ShotPlayer()
        self.events=queue.Queue();self.stop_event=threading.Event();self.running=False;self.closed=False
        ttk.Label(self,text='分镜与资产工作台',style='Title.TLabel').pack(anchor='w',pady=(0,12))
        row=ttk.Frame(self);row.pack(fill='x')
        ttk.Entry(row,textvariable=self.folder,state='readonly').pack(side='left',fill='x',expand=True)
        self.choose_btn=ttk.Button(row,text='选择作品输出目录',command=self.choose);self.choose_btn.pack(side='left',padx=8)
        self.refresh_btn=ttk.Button(row,text='重新载入',command=self.reload);self.refresh_btn.pack(side='left')
        self.tabs=ttk.Notebook(self);self.tabs.pack(fill='both',expand=True,pady=12)
        board=ttk.Frame(self.tabs,padding=12);library=ttk.Frame(self.tabs,padding=12)
        self.tabs.add(board,text='分镜与提示词');self.tabs.add(library,text='角色／场景／道具资产库')
        self.episode_box=ttk.Combobox(board,textvariable=self.episode_var,state='readonly')
        self.episode_box.pack(fill='x');self.episode_box.bind('<<ComboboxSelected>>',lambda _:self.load_shots())
        panes=ttk.Panedwindow(board,orient='horizontal');panes.pack(fill='both',expand=True,pady=8)
        left=ttk.Frame(panes);right=ttk.Frame(panes);panes.add(left,weight=1);panes.add(right,weight=2)
        self.shots=ttk.Treeview(left,columns=('time',),show='tree headings',selectmode='browse',height=8)
        self.shots.heading('#0',text='实际分镜');self.shots.heading('time',text='时间区间')
        self.shots.column('#0',width=135);self.shots.column('time',width=145)
        scroll=ttk.Scrollbar(left,command=self.shots.yview);self.shots.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');self.shots.pack(fill='both',expand=True)
        self.shots.bind('<<TreeviewSelect>>',lambda _:self.show_shot())
        self.preview=ttk.Label(right,anchor='center');self.preview.pack(fill='x')
        playbar=ttk.Frame(right);playbar.pack(fill='x',pady=4)
        ttk.Button(playbar,text='播放片段（无声）',command=self.play_shot).pack(side='left')
        self.pause_btn=ttk.Button(playbar,text='暂停',command=self.pause_playback);self.pause_btn.pack(side='left',padx=5)
        ttk.Button(playbar,text='定位原视频',command=self.locate_source).pack(side='left')
        self.bound_label=ttk.Label(right,text='未绑定资产',wraplength=470);self.bound_label.pack(fill='x')
        self.bind_btn=ttk.Button(right,text='绑定本镜头的角色／场景／道具',command=self.bind_assets);self.bind_btn.pack(anchor='w',pady=4)
        ttk.Label(right,text='分镜提示词（可编辑，保存后用于后续工程与演示）').pack(anchor='w',pady=5)
        self.prompt=tk.Text(right,height=7,wrap='word',undo=True);self.prompt.pack(fill='both',expand=True)
        self.save_btn=ttk.Button(right,text='保存提示词',command=self.save_prompt,style='Accent.TButton');self.save_btn.pack(anchor='e',pady=6)
        self.png_btn=ttk.Button(right,text='更新本集工程图（不重复调用AI）',command=self.render_current)
        self.png_btn.pack(anchor='e',pady=3)
        toolbar=ttk.Frame(library);toolbar.pack(fill='x')
        self.identify_btn=ttk.Button(toolbar,text='识别跨集资产',command=lambda:self.start(self.identify));self.identify_btn.pack(side='left')
        self.one_btn=ttk.Button(toolbar,text='生成选中设定图',command=self.generate_one);self.one_btn.pack(side='left',padx=8)
        self.all_btn=ttk.Button(toolbar,text='生成／修复未完成设定图',command=lambda:self.start(lambda:self.generate(None)));self.all_btn.pack(side='left')
        self.import_btn=ttk.Button(toolbar,text='导入参考图',command=self.import_reference);self.import_btn.pack(side='left',padx=8)
        self.assets=ttk.Treeview(library,columns=('kind','state'),show='tree headings',selectmode='browse',height=7)
        self.assets.heading('#0',text='资产名称');self.assets.heading('kind',text='类别');self.assets.heading('state',text='生成状态')
        self.assets.column('#0',width=240);self.assets.column('kind',width=85);self.assets.column('state',width=150)
        self.assets.pack(fill='both',expand=True,pady=8);self.assets.bind('<<TreeviewSelect>>',lambda _:self.show_asset())
        self.asset_preview=ttk.Label(library,anchor='center');self.asset_preview.pack(fill='x')
        self.asset_text=tk.Text(library,height=4,wrap='word',state='disabled');self.asset_text.pack(fill='x')
        foot=ttk.Frame(self);foot.pack(fill='x')
        self.html_btn=ttk.Button(foot,text='更新HTML工作台',command=lambda:self.start(lambda:self.demo(record_video=False)));self.html_btn.pack(side='left')
        self.demo_btn=ttk.Button(foot,text='生成演示视频',command=lambda:self.start(self.demo));self.demo_btn.pack(side='left',padx=8)
        self.proof_btn=ttk.Button(foot,text='导出结构化证明包',command=lambda:self.start(self.proof));self.proof_btn.pack(side='left',padx=8)
        ttk.Button(foot,text='停止',command=self.stop_event.set).pack(side='left',padx=10)
        ttk.Label(self,textvariable=self.status).pack(fill='x',pady=5)
        self.log=tk.Text(self,height=4,wrap='word',state='disabled');self.log.pack(fill='x');configure_log(self.log)
        self.buttons=[self.choose_btn,self.refresh_btn,self.save_btn,self.png_btn,self.identify_btn,self.one_btn,self.all_btn,self.html_btn,self.demo_btn,self.import_btn,self.bind_btn,self.proof_btn]
        self.play_timer=self.after(33,self.poll_playback)
        self.timer=self.after(150,self.poll)
        self.bind('<Destroy>',lambda event:self.shutdown() if event.widget is self else None,add='+')

    def choose(self):
        self.maybe_save()
        folder=filedialog.askdirectory(parent=self,title='选择作品输出目录（包含AI分镜工程图）')
        if folder:self.folder.set(folder);self.reload()

    def reload(self):
        if not self.folder.get():return
        try:
            self.output_dir=Path(self.folder.get())
            self.root_path,self.episodes=project_store.load_project(self.output_dir)
            if not self.episodes:raise ValueError('此目录没有分镜项目，请先勾选分镜工程图、资产库或工程演示视频处理作品。')
            self.player.stop()
            self.current=None
            self.episode_box['values']=[f'第{e["episode"]}集 · {e["sourcePath"]}' for e in self.episodes]
            self.episode_box.current(0);self.load_shots();self.load_assets()
            self.status.set(f'已载入 {len(self.episodes)} 集，可编辑提示词或识别资产。')
        except Exception as error:messagebox.showerror('项目读取失败',str(error),parent=self)

    def maybe_save(self):
        if not self.current:return
        old_episode=next((e for e in self.episodes if e['episode']==self.current[0]),None)
        old_shot=next((s for s in old_episode['shots'] if s['index']==self.current[1]),None) if old_episode else None
        if old_shot and self.prompt.get('1.0','end-1c')!=old_shot['analysis'].get('prompt',''):
            if messagebox.askyesno('未保存的提示词','保存当前修改后再切换？选择“否”会放弃未保存内容。',parent=self):
                self.save_prompt()

    def load_shots(self):
        self.maybe_save()
        self.player.stop()
        self.shots.delete(*self.shots.get_children());self.current=None
        if self.episode_box.current()<0:return
        for shot in self.episodes[self.episode_box.current()]['shots']:
            self.shots.insert('', 'end',iid=str(shot['index']),text=f'镜头 {shot["index"]}',
                values=(f'{shot["startMs"]/1000:.1f}–{shot["endMs"]/1000:.1f}秒',))
        if self.shots.get_children():self.shots.selection_set(self.shots.get_children()[0])

    def picture(self,widget,path):
        widget.configure(image='');widget.photo=None
        with Image.open(path) as image:
            widget.photo=ImageTk.PhotoImage(ImageOps.contain(image.convert('RGB'),(360,170)))
        widget.configure(image=widget.photo)

    def show_shot(self):
        if self.running or not self.shots.selection() or not self.episodes:return
        episode=self.episodes[self.episode_box.current()]
        new_current=(episode['episode'],int(self.shots.selection()[0]))
        if self.current and self.current!=new_current:
            self.maybe_save()
        shot=next(s for s in episode['shots'] if s['index']==int(self.shots.selection()[0]))
        self.player.stop();self.pause_btn.configure(text='暂停')
        self.current=(episode['episode'],shot['index'])
        self.bound_label.configure(text='绑定资产：'+('、'.join(a['name'] for a in shot.get('assetReferences',[])) or '未绑定'))
        self.prompt.delete('1.0','end');self.prompt.insert('1.0',shot['analysis'].get('prompt',''))
        try:self.picture(self.preview,project_store.media_path(self.root_path,shot['previewPath']))
        except Exception as error:self.status.set(str(error))

    def save_prompt(self):
        if self.current is None:return
        try:
            episode=project_store.save_prompt(self.output_dir,*self.current,self.prompt.get('1.0','end-1c'))
            self.episodes=[episode if e['episode']==episode['episode'] else e for e in self.episodes]
            self.status.set('提示词已保存；可重新生成演示视频。既有PNG不自动重新渲染。')
        except Exception as error:messagebox.showerror('保存失败',str(error),parent=self)

    def render_current(self):
        if self.current is None:return
        number=self.current[0]
        self.start(lambda:self.render_episode(number))

    def render_episode(self,number):
        from ..delivery_repair import load_analysis,record_episode
        from ..storyboard.workbench import export_episode,export_index
        out=self.output_dir
        _,episodes=project_store.load_project(out)
        previous=next(e for e in episodes if e['episode']==number)
        cache=out/'.delivery-cache'/f'analysis-{number:04d}.json'
        if not cache.is_file():raise ValueError('缺少内容分析缓存，请先重新生成该集分镜')
        analysis=load_analysis(cache)
        root=out/'AI分镜工程图'
        episode=export_episode(root,number,analysis.video_path,analysis,None,self.emit,self.stop_event.is_set,
                               title=out.name,previous=previous)
        if episode is None:return
        project_store.write_json(root/f'episode-{number:04d}.json',episode)
        journal=self.journal()
        if journal:record_episode(journal,number,analysis.video_path,episode)
        _,updated=project_store.load_project(out)
        export_index(root,out.name,updated)

    def load_assets(self):
        data=asset_library.read_catalog(self.output_dir);self.assets.delete(*self.assets.get_children())
        for row in data['assets']:
            state={'complete':'已生成并核对','uploaded':'上传参考','pending':'待生成','failed':'失败，可重试'}.get(row['status'],row['status'])
            self.assets.insert('','end',iid=row['id'],text=row['name'],values=(asset_library.KINDS[row['kind']],state))

    def show_asset(self):
        if not self.assets.selection():return
        out=self.output_dir;data=asset_library.read_catalog(out)
        asset=next(a for a in data['assets'] if a['id']==self.assets.selection()[0])
        self.asset_text.configure(state='normal');self.asset_text.delete('1.0','end')
        self.asset_text.insert('1.0',asset['description']+('\n错误：'+asset['error'] if asset.get('error') else ''));self.asset_text.configure(state='disabled')
        try:
            path=asset.get('imagePath') or next(r['imagePath'] for r in data['references'] if r['id'] in asset['referenceIds'])
            self.picture(self.asset_preview,project_store.media_path(out,path))
        except Exception as error:self.status.set(str(error))

    def play_shot(self):
        if self.current is None:return
        episode=next(e for e in self.episodes if e['episode']==self.current[0])
        shot=next(s for s in episode['shots'] if s['index']==self.current[1])
        try:
            path=source_path(self.output_dir,episode)
            self.player.play(path,episode['sourceFingerprint'],shot['startMs'],shot['endMs'])
            self.pause_btn.configure(text='暂停');self.status.set('正在校验并播放原视频片段（无声）…')
        except Exception as error:self.status.set(str(error))

    def pause_playback(self):
        paused=self.player.toggle_pause()
        self.pause_btn.configure(text='继续' if paused else '暂停')

    def locate_source(self):
        if self.current is None:return
        path=filedialog.askopenfilename(parent=self,title='定位此集原视频',filetypes=[('视频','*.mp4 *.mov *.mkv *.avi'),('所有文件','*')])
        if path:
            episode=next(e for e in self.episodes if e['episode']==self.current[0])
            episode['sourceFile']=path
            # Playback verifies content fingerprint in its worker before opening frames.
            self.play_shot()

    def poll_playback(self):
        if self.closed:return
        while not self.player.frames.empty():
            token,kind,value=self.player.frames.get_nowait()
            if token!=self.player.generation:continue
            if kind=='frame':
                self.preview.photo=ImageTk.PhotoImage(value)
                self.preview.configure(image=self.preview.photo)
            else:self.status.set(value)
        self.play_timer=self.after(33,self.poll_playback)

    def bind_assets(self):
        if self.current is None:return
        self.maybe_save()
        data=asset_library.read_catalog(self.output_dir)
        if not data['assets']:
            messagebox.showinfo('暂无资产','请先识别资产或导入参考图。',parent=self);return
        episode=next(e for e in self.episodes if e['episode']==self.current[0])
        shot=next(s for s in episode['shots'] if s['index']==self.current[1])
        dialog=tk.Toplevel(self);dialog.title('绑定镜头资产');dialog.transient(self.winfo_toplevel())
        ttk.Label(dialog,text='按住 Command / Ctrl 多选；取消全部选择可解除绑定。',padding=12).pack()
        tree=ttk.Treeview(dialog,columns=('kind',),show='tree headings',selectmode='extended',height=10)
        tree.heading('#0',text='资产名称');tree.heading('kind',text='类别');tree.pack(fill='both',expand=True,padx=12)
        for a in data['assets']:
            tree.insert('','end',iid=a['id'],text=a['name'],values=(asset_library.KINDS[a['kind']],))
        tree.selection_set([a for a in shot.get('assetIds',[]) if tree.exists(a)])
        def save():
            try:
                updated=project_store.save_asset_bindings(self.output_dir,*self.current,list(tree.selection()))
                self.episodes=[updated if e['episode']==updated['episode'] else e for e in self.episodes]
                dialog.destroy();self.show_shot();self.status.set('镜头资产绑定已保存；可更新工程图或重新生成演示视频。')
            except Exception as error:messagebox.showerror('绑定失败',str(error),parent=dialog)
        ttk.Button(dialog,text='保存绑定',style='Accent.TButton',command=save).pack(pady=12)
        dialog.grab_set()

    def import_reference(self):
        if not self.output_dir:return
        path=filedialog.askopenfilename(parent=self,title='导入资产参考图',filetypes=[('图片','*.jpg *.jpeg *.png *.webp')])
        if not path:return
        dialog=tk.Toplevel(self);dialog.title('导入参考图');dialog.transient(self.winfo_toplevel())
        name=tk.StringVar(value=Path(path).stem[:80]);kind=tk.StringVar(value='角色')
        ttk.Label(dialog,text='资产名称').pack(anchor='w',padx=16,pady=(16,3))
        ttk.Entry(dialog,textvariable=name,width=40).pack(padx=16)
        ttk.Label(dialog,text='类别').pack(anchor='w',padx=16,pady=(10,3))
        ttk.Combobox(dialog,textvariable=kind,values=list(asset_library.KINDS.values()),state='readonly').pack(fill='x',padx=16)
        ttk.Label(dialog,text='外观描述（可选）').pack(anchor='w',padx=16,pady=(10,3))
        description=tk.Text(dialog,height=4,width=40,wrap='word');description.pack(padx=16)
        def save():
            title=name.get().strip();category=next(k for k,v in asset_library.KINDS.items() if v==kind.get());text=description.get('1.0','end-1c')
            dialog.destroy()
            self.start(lambda:asset_library.import_asset(self.output_dir,path,category,title,text))
        ttk.Button(dialog,text='导入参考图（不调用AI）',command=save,style='Accent.TButton').pack(pady=16)
        dialog.grab_set()

    def journal(self):
        path=self.output_dir/'.delivery-state.json'
        return Journal(path) if path.is_file() else None

    def logged_call(self,key,kind,label,action,**details):
        journal=self.journal()
        return journal.call(key,kind,label,action,**details) if journal else action()

    def identify(self):
        return self.logged_call('asset-catalog','asset-catalog','跨集资产识别',
            lambda:asset_library.identify_assets(self.output_dir,self.emit,self.stop_event.is_set))

    def generate_one(self):
        selected=self.assets.selection()
        if selected:self.start(lambda:self.generate(selected[0]))

    def generate(self,aid):
        out=self.output_dir;data=asset_library.read_catalog(out)
        for asset in data['assets']:
            if self.stop_event.is_set():break
            if aid and asset['id']!=aid:continue
            if not aid and asset['status']=='complete':continue
            try:
                self.logged_call('asset:'+asset['id'],'asset-image','资产图：'+asset['name'],
                    lambda a=asset:asset_library.generate_asset(out,a['id'],self.emit,self.stop_event.is_set,force=bool(aid)),asset_id=asset['id'])
            except Exception as error:self.emit('delivery',f'资产生成失败：{asset["name"]} — {error}')

    def proof(self):
        from ..proof_package import build_proof
        return self.logged_call('proof-package','proof-package','结构化证明包',lambda:build_proof(
            self.output_dir,self.output_dir.name,self.stop_event.is_set,self.emit,
            lambda text,value:self.events.put(('status',text))))

    def demo(self,*,record_video=True):
        from ..demo_video import export_demo,export_workbench
        from ..delivery_repair import load_analysis
        out=self.output_dir
        videos=[load_analysis(p).video_path for p in sorted((out/'.delivery-cache').glob('analysis-*.json'))]
        videos=[p for p in videos if p.is_file()]
        key='demo-video' if record_video else 'html-workbench'
        export=export_demo if record_video else export_workbench
        return self.logged_call(key,key,'工程演示视频' if record_video else 'HTML工作台',lambda:export(out,out.name,videos,self.stop_event.is_set,self.emit,
            lambda stage,value:self.events.put(('status',f'{stage} {value if value is not None else ""}'))),videos=videos)

    def emit(self,*args):self.events.put(('log',str(args[-1])))

    def start(self,action):
        if self.running:return
        if not self.episodes:messagebox.showinfo('选择项目','请先选择作品输出目录。',parent=self);return
        self.maybe_save();self.player.stop()
        self.running=True;self.stop_event.clear()
        self.prompt.configure(state='disabled');self.episode_box.configure(state='disabled')
        for button in self.buttons:button.configure(state='disabled')
        self.status.set('正在处理，可点击停止。')
        def worker():
            try:action()
            except Exception as error:self.emit('delivery','任务失败 — '+str(error))
            finally:self.events.put(('done','任务已结束，请查看日志。'))
        threading.Thread(target=worker,daemon=True).start()

    def poll(self):
        if self.closed:return
        while not self.events.empty():
            kind,text=self.events.get()
            if kind=='log':
                self.log.configure(state='normal');self.log.insert('end',text+'\n',log_tags(text));self.log.see('end');self.log.configure(state='disabled')
            elif kind=='done':
                self.running=False
                self.prompt.configure(state='normal');self.episode_box.configure(state='readonly')
                for button in self.buttons:button.configure(state='normal')
                self.load_assets()
                if self.output_dir:
                    _,self.episodes=project_store.load_project(self.output_dir)
                    self.show_shot()
                self.status.set(text)
            else:self.status.set(text)
        self.timer=self.after(150,self.poll)

    def shutdown(self):
        self.closed=True;self.stop_event.set();self.player.stop()
        if self.play_timer:self.after_cancel(self.play_timer)
        if self.timer:self.after_cancel(self.timer)

"""Manage reusable processing settings without copying user directories or keys."""
import tkinter as tk
from tkinter import ttk,filedialog,messagebox,simpledialog
from .. import processing_schemes
from . import theme


def manage_schemes(parent,capture,apply):
    window=tk.Toplevel(parent);window.title('处理方案库');window.geometry('800x650');window.minsize(700,600);window.transient(parent.winfo_toplevel())
    frame=ttk.Frame(window,padding=20);frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='处理方案库',style='Title.TLabel').pack(anchor='w')
    ttk.Label(frame,text='使用方法：①选中预置方案并应用 → ②设置输入／输出目录 → ③开始处理。\n修改参数后可“保存当前为新方案”，供单作品与批量共用；目录和密钥不写入方案。',foreground=theme.MUTED,wraplength=650).pack(fill='x',pady=(8,12))
    try:store=processing_schemes.Store()
    except Exception as error:window.destroy();messagebox.showerror('方案库不可用',str(error),parent=parent);return
    host=ttk.Frame(frame);host.pack(fill='both',expand=True)
    tree=ttk.Treeview(host,columns=('mode',),show='tree headings',selectmode='browse',height=7)
    tree.heading('#0',text='方案名称');tree.heading('mode',text='处理模式／来源');tree.column('#0',width=380);tree.column('mode',width=160)
    scroll=ttk.Scrollbar(host,command=tree.yview);scroll.pack(side='right',fill='y');tree.configure(yscrollcommand=scroll.set);tree.pack(fill='both',expand=True)
    def refresh(selected=None):
        tree.delete(*tree.get_children())
        for row in store.list(include_builtins=True):tree.insert('','end',iid=row['id'],text=row['name'],values=(store.get(row['id'])['mode']+(' · 预置' if row.get('builtin') else ' · 我的方案'),))
        selected=selected or 'builtin:standard'
        if selected and tree.exists(selected):tree.selection_set(selected);tree.focus(selected)
        preview()
    edit_buttons=[]
    description=tk.StringVar(value='')
    ttk.Label(frame,textvariable=description,foreground=theme.MUTED,wraplength=720,justify='left').pack(fill='x',pady=(10,4))
    def preview(*_):
        selected=tree.selection()
        if not selected:return
        key=selected[0];value=store.get(key);settings=value['settings'];options=value['options']
        summary=processing_schemes.BUILTIN_DESCRIPTIONS.get(key,'我的方案：可更新、导出或删除。')
        summary+=f"\n视频码率 {settings['bitrate_mbps']:g} Mbps · 编码 {settings['encoder_mode']}"
        if settings['merge_full_series']:summary+=f" · 每段 {settings['long_video_segment_minutes']} 分钟 · 末集下限 {settings['long_video_min_tail_minutes'] or 2} 分钟"
        elif options.get('merge_episodes',1)>1:summary+=f" · 每{options['merge_episodes']}集合并为1集"
        else:summary+=' · 不合并、不分段'
        for button in edit_buttons:button.configure(state='disabled' if key in processing_schemes.BUILTIN_DESCRIPTIONS else 'normal')
        description.set(summary)
    tree.bind('<<TreeviewSelect>>',preview)
    def selected():
        rows=tree.selection()
        if not rows:raise ValueError('请先选择方案')
        return rows[0]
    def action(fn):
        try:fn()
        except Exception as error:messagebox.showerror('方案操作未完成',str(error),parent=window)
    def save(update=False):
        key=selected() if update else None
        initial=store.get(key)['name'] if key else ''
        name=simpledialog.askstring('保存当前设置','方案名称',initialvalue=initial,parent=window)
        if name is None:return
        value=capture();value.update(schema=processing_schemes.SCHEMA,name=name)
        refresh(store.save(value,key=key))
    def use():
        apply(store.get(selected()));window.destroy()
    def remove():
        key=selected()
        if messagebox.askyesno('删除方案','删除选中方案？已创建的任务不受影响。',parent=window):store.delete(key);refresh()
    def import_one():
        path=filedialog.askopenfilename(parent=window,filetypes=[('处理方案','*.json')])
        if path:refresh(store.import_file(path))
    def export_one():
        key=selected();path=filedialog.asksaveasfilename(parent=window,initialfile='处理方案.json',defaultextension='.json',filetypes=[('处理方案','*.json')])
        if path:store.export_file(key,path)
    row=ttk.Frame(frame);row.pack(fill='x',pady=(12,6))
    for text,fn in [('保存当前为新方案',lambda:save()),('更新选中方案',lambda:save(True)),('删除',remove)]:
        button=ttk.Button(row,text=text,command=lambda f=fn:action(f));button.pack(side='left',padx=(0,6))
        if text!='保存当前为新方案':edit_buttons.append(button)
    row=ttk.Frame(frame);row.pack(fill='x')
    ttk.Button(row,text='导入JSON',command=lambda:action(import_one)).pack(side='left')
    ttk.Button(row,text='导出JSON',command=lambda:action(export_one)).pack(side='left',padx=6)
    ttk.Button(row,text='应用选中方案',style='Accent.TButton',command=lambda:action(use)).pack(side='right')
    tree.bind('<Double-1>',lambda _event:action(use))
    refresh();window.grab_set();window.wait_window()

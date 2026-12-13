"""Manage reusable processing settings without copying user directories or keys."""
import tkinter as tk
from tkinter import ttk,filedialog,messagebox,simpledialog
from .. import processing_schemes
from . import theme


def manage_schemes(parent,capture,apply):
    window=tk.Toplevel(parent);window.title('处理方案库');window.geometry('710x490');window.transient(parent.winfo_toplevel())
    frame=ttk.Frame(window,padding=20);frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='处理方案库',style='Title.TLabel').pack(anchor='w')
    ttk.Label(frame,text='保存处理参数、交付选项和合并设置，单作品与批量共用。\n目录、卡密、API Key及模板文件不随方案导出。',foreground=theme.MUTED,wraplength=650).pack(fill='x',pady=(8,12))
    try:store=processing_schemes.Store()
    except Exception as error:window.destroy();messagebox.showerror('方案库不可用',str(error),parent=parent);return
    host=ttk.Frame(frame);host.pack(fill='both',expand=True)
    tree=ttk.Treeview(host,columns=('mode',),show='tree headings',selectmode='browse',height=7)
    tree.heading('#0',text='方案名称');tree.heading('mode',text='处理模式');tree.column('#0',width=380);tree.column('mode',width=160)
    scroll=ttk.Scrollbar(host,command=tree.yview);scroll.pack(side='right',fill='y');tree.configure(yscrollcommand=scroll.set);tree.pack(fill='both',expand=True)
    def refresh(selected=None):
        tree.delete(*tree.get_children())
        for row in store.list():tree.insert('','end',iid=row['id'],text=row['name'],values=(store.get(row['id'])['mode'],))
        if selected and tree.exists(selected):tree.selection_set(selected)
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
    for text,fn in [('保存当前为新方案',lambda:save()),('更新选中方案',lambda:save(True)),('删除',remove)]:ttk.Button(row,text=text,command=lambda f=fn:action(f)).pack(side='left',padx=(0,6))
    row=ttk.Frame(frame);row.pack(fill='x')
    ttk.Button(row,text='导入JSON',command=lambda:action(import_one)).pack(side='left')
    ttk.Button(row,text='导出JSON',command=lambda:action(export_one)).pack(side='left',padx=6)
    ttk.Button(row,text='应用选中方案',style='Accent.TButton',command=lambda:action(use)).pack(side='right')
    refresh();window.grab_set();window.wait_window()

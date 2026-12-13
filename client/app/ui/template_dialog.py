"""Report template library and drag-to-calibrate page editor."""
from __future__ import annotations
import copy
import datetime
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import ttk,filedialog,messagebox,simpledialog,colorchooser
from PIL import ImageTk
from .. import report_templates as templates
from . import theme
from .workspace import ScrollPage


class TemplateDialog(tk.Toplevel):
    def __init__(self,parent,on_select,current='',store=None):
        super().__init__(parent);self.title('报审模板库与字段校准');self.geometry('1120x780');self.minsize(980,680)
        self.transient(parent.winfo_toplevel());self.on_select=on_select;self.current=current
        self.store=store or templates.Store();self.path=None;self.key=None;self.fields=[];self.data=None;self.selected=None
        self.closed=False;self.dirty=False;self.busy=False;self.events=queue.Queue();self.drag=None;self.scale=1;self.photo=None;self.repaint=None
        self.protocol('WM_DELETE_WINDOW',self.close)
        outer=ttk.Frame(self,padding=16);outer.pack(fill='both',expand=True)
        outer.columnconfigure(0,weight=1);outer.rowconfigure(2,weight=1)
        ttk.Label(outer,text='报审模板库与字段校准',style='Title.TLabel').grid(row=0,column=0,sticky='w')
        ttk.Label(outer,text='导入底稿 → 添加或识别字段 → 拖动与调整边框 → 保存版本 → 选用。旧版本保留供历史任务复用。',foreground=theme.MUTED,wraplength=920).grid(row=1,column=0,sticky='ew',pady=(6,12))
        body=ttk.Frame(outer);body.grid(row=2,column=0,sticky='nsew');body.columnconfigure(1,weight=1);body.rowconfigure(0,weight=1)
        left=ttk.Frame(body,width=190);left.grid(row=0,column=0,sticky='ns',padx=(0,12))
        self.library=ttk.Treeview(left,columns=('state',),show='tree headings',height=7,selectmode='browse');self.library.heading('#0',text='模板名称');self.library.heading('state',text='状态');self.library.column('#0',width=130);self.library.column('state',width=60);self.library.pack(fill='both',expand=True)
        self.library.bind('<<TreeviewSelect>>',self.select_template)
        row=ttk.Frame(left);row.pack(fill='x',pady=8)
        ttk.Button(row,text='导入底稿／包',command=self.import_file).pack(fill='x')
        ttk.Button(row,text='导出模板包',command=self.export_file).pack(fill='x',pady=4)
        ttk.Button(row,text='切换启用／停用',command=self.toggle).pack(fill='x')
        center=ttk.Frame(body);center.grid(row=0,column=1,sticky='nsew');center.rowconfigure(1,weight=1);center.columnconfigure(0,weight=1)
        top=ttk.Frame(center);top.grid(row=0,column=0,sticky='ew',pady=(0,8))
        ttk.Label(top,text='页码').pack(side='left');self.page=tk.StringVar(value='1');self.pages=ttk.Combobox(top,textvariable=self.page,values=('1',),width=5,state='readonly');self.pages.pack(side='left',padx=6);self.pages.bind('<<ComboboxSelected>>',lambda _:self.paint())
        ttk.Button(top,text='识别本页字段',command=self.locate).pack(side='right')
        self.canvas=tk.Canvas(center,bg='#dfe5ed',highlightthickness=0);self.canvas.grid(row=1,column=0,sticky='nsew')
        self.canvas.bind('<Configure>',lambda _:self.schedule_paint());self.canvas.bind('<ButtonPress-1>',self.press);self.canvas.bind('<B1-Motion>',self.motion);self.canvas.bind('<ButtonRelease-1>',lambda _:setattr(self,'drag',None))
        self.properties=ScrollPage(body,height=300);self.properties.canvas.configure(width=240)
        self.properties.grid(row=0,column=2,sticky='ns',padx=(12,0))
        right=self.properties.body
        ttk.Label(right,text='页面字段',style='PageSection.TLabel').pack(anchor='w')
        self.list=tk.Listbox(right,height=6,exportselection=False);self.list.pack(fill='x',pady=(8,6));self.list.bind('<<ListboxSelect>>',self.choose_field)
        self.add_kind=tk.StringVar(value='作品名称');ttk.Combobox(right,textvariable=self.add_kind,values=tuple(templates.FIELDS.values()),state='readonly',width=18).pack(fill='x')
        row=ttk.Frame(right);row.pack(fill='x',pady=6);ttk.Button(row,text='添加',command=self.add_field).pack(side='left');ttk.Button(row,text='移除',command=self.remove_field).pack(side='left',padx=4)
        form=ttk.Frame(right);form.pack(fill='x');self.vars={}
        for index,(key,label) in enumerate((('x','左侧 %'),('y','顶部 %'),('width','宽度 %'),('height','高度 %'),('fontSize','字号'))):
            ttk.Label(form,text=label).grid(row=index,column=0,sticky='w',pady=3);var=tk.StringVar();self.vars[key]=var;ttk.Entry(form,textvariable=var,width=10).grid(row=index,column=1,padx=(8,0),pady=3)
        self.color=tk.StringVar(value='#111111');ttk.Button(right,text='选择文字颜色',command=self.choose_color).pack(fill='x',pady=(8,4))
        self.align=tk.StringVar(value='left');ttk.Combobox(right,textvariable=self.align,values=('left','center','right'),state='readonly').pack(fill='x')
        self.clear=tk.BooleanVar(value=False);ttk.Checkbutton(right,text='覆盖字段区白底',variable=self.clear).pack(anchor='w',pady=8)
        ttk.Button(right,text='更新字段尺寸／样式',command=self.update_field).pack(fill='x')
        ttk.Label(right,text='白底覆盖会擦掉框内原文字或线条，\n仅在需要时启用。识别结果需人工确认。',foreground=theme.MUTED,wraplength=210).pack(fill='x',pady=10)
        self.properties.bind_content()
        bottom=ttk.Frame(outer);bottom.grid(row=3,column=0,sticky='ew',pady=(12,0))
        ttk.Button(bottom,text='保存校准版本',command=self.save).pack(side='left')
        ttk.Button(bottom,text='使用内置标准模板',command=self.use_builtin).pack(side='left',padx=8)
        ttk.Button(bottom,text='选用当前模板',style='Accent.TButton',command=self.use).pack(side='right')
        self.status=tk.StringVar(value='导入PDF、Word或图片；图片也可用OCR识别字段建议。');ttk.Label(outer,textvariable=self.status,wraplength=920,foreground=theme.MUTED).grid(row=4,column=0,sticky='ew',pady=(8,0))
        self.reload();self.timer=self.after(100,self.poll);self.grab_set()
        self.bind('<Destroy>',lambda event:self._cancel_pending() if event.widget is self else None,add='+')
    def reload(self,selected=None):
        self.library.delete(*self.library.get_children())
        for row in self.store.list():self.library.insert('','end',iid=row['id'],text=row['name'],values=('启用' if row['enabled'] else '停用',))
        if selected:self.library.selection_set(selected)
    def select_template(self,event=None):
        rows=self.library.selection()
        if not rows or rows[0]==self.key:return
        if self.dirty:
            if not messagebox.askyesno('尚未保存','放弃当前未保存的字段调整并切换模板？',parent=self):
                if self.key:self.library.selection_set(self.key)
                return
        row=next(r for r in self.store.list() if r['id']==rows[0])
        try:
            data=templates.load(row['path'])
            self.key=row['id'];self.path=Path(row['path']);self.data=data;self.fields=copy.deepcopy(data['fields']);self.selected=None;self.dirty=False
            self.pages.configure(values=tuple(str(i+1) for i in range(len(data['pages']))));self.page.set('1');self.refresh_fields();self.paint()
        except Exception as error:self.error(error)
    def refresh_fields(self):
        self.list.delete(0,'end')
        for item in self.fields:self.list.insert('end',f"第{item['page']+1}页 · {templates.FIELDS[item['key']]}")
        if self.selected is not None and self.selected<len(self.fields):self.list.selection_set(self.selected)
    def choose_field(self,event=None):
        rows=self.list.curselection()
        if rows:self.selected=rows[0];self.page.set(str(self.fields[self.selected]['page']+1));self.fill_form();self.paint()
    def fill_form(self):
        if self.selected is None:return
        item=self.fields[self.selected]
        for key,var in self.vars.items():var.set(f"{item[key]*(1 if key=='fontSize' else 100):.2f}")
        self.align.set(item.get('align','left'));self.color.set(item.get('color','#111111'));self.clear.set(item.get('clear',False))
    def add_field(self):
        if not self.path:return
        key=next(k for k,v in templates.FIELDS.items() if v==self.add_kind.get());self.fields.append(templates.field(key,int(self.page.get())-1))
        self.selected=len(self.fields)-1;self.dirty=True;self.refresh_fields();self.fill_form();self.paint()
    def remove_field(self):
        if self.selected is None:return
        self.fields.pop(self.selected);self.selected=None;self.dirty=True;self.refresh_fields();self.paint()
    def update_field(self):
        if self.selected is None:return
        try:
            item=dict(self.fields[self.selected])
            for key,var in self.vars.items():item[key]=float(var.get())/(1 if key=='fontSize' else 100)
            item.update(color=self.color.get(),align=self.align.get(),clear=self.clear.get())
            fields=copy.deepcopy(self.fields);fields[self.selected]=item;templates.validate(dict(self.data,fields=fields))
            self.fields=fields;self.dirty=True;self.paint()
        except Exception as error:self.error(error)
    def choose_color(self):
        color=colorchooser.askcolor(self.color.get(),parent=self)[1]
        if color:self.color.set(color)
    def schedule_paint(self):
        if self.repaint:self.after_cancel(self.repaint)
        self.repaint=self.after(60,self.paint)
    def paint(self):
        if self.repaint:self.after_cancel(self.repaint)
        self.repaint=None
        if not self.path or self.closed:return
        try:
            page=int(self.page.get())-1
            image=templates.render_pages(self.path,'作品名称预览',12,7200,{'institution':'报审机构预览','report_date':datetime.date.today().isoformat()},fields=self.fields,preview=True,only_page=page)[0]
            cw,ch=max(1,self.canvas.winfo_width()),max(1,self.canvas.winfo_height())
            self.scale=min((cw-16)/image.width,(ch-16)/image.height);self.scale=max(.01,self.scale)
            width,height=max(1,round(image.width*self.scale)),max(1,round(image.height*self.scale));self.page_size=(width,height)
            self.offset=((cw-width)//2,(ch-height)//2)
            image=image.resize((width,height));self.photo=ImageTk.PhotoImage(image,master=self)
            self.canvas.delete('all');self.canvas.create_image(*self.offset,image=self.photo,anchor='nw')
            for i,item in enumerate(self.fields):
                if item['page']!=page:continue
                x=self.offset[0]+item['x']*width;y=self.offset[1]+item['y']*height
                self.canvas.create_rectangle(x,y,x+item['width']*width,y+item['height']*height,outline='#2563eb' if i==self.selected else '#94a3b8',width=2)
        except Exception as error:self.status.set('模板预览未完成：'+str(error))
    def press(self,event):
        if not self.path or not hasattr(self,'page_size'):return
        w,h=self.page_size;x=(event.x-self.offset[0])/w;y=(event.y-self.offset[1])/h
        for i in reversed(range(len(self.fields))):
            f=self.fields[i]
            if f['page']==int(self.page.get())-1 and f['x']<=x<=f['x']+f['width'] and f['y']<=y<=f['y']+f['height']:
                self.selected=i;self.drag=(x-f['x'],y-f['y']);self.refresh_fields();self.fill_form();self.paint();break
    def motion(self,event):
        if self.drag is None or self.selected is None:return
        w,h=self.page_size;f=self.fields[self.selected]
        f['x']=max(0,min(1-f['width'],(event.x-self.offset[0])/w-self.drag[0]));f['y']=max(0,min(1-f['height'],(event.y-self.offset[1])/h-self.drag[1]))
        self.dirty=True;self.fill_form();self.schedule_paint()
    def work(self,fn):
        if self.busy:return
        self.busy=True;self.status.set('正在处理模板，请稍候…')
        def run():
            try:self.events.put(('result',fn()))
            except Exception as error:self.events.put(('error',str(error)))
        threading.Thread(target=run,daemon=True,name='report-template').start()
    def import_file(self):
        path=filedialog.askopenfilename(parent=self,filetypes=[('底稿或模板包','*.pdf *.docx *.png *.jpg *.jpeg *.webp *.zip')])
        if not path:return
        name=simpledialog.askstring('模板名称','给模板起一个名称',initialvalue=Path(path).stem,parent=self)
        if name:self.work(lambda:('import',self.store.import_file(path,name)))
    def export_file(self):
        if not self.key:return
        path=filedialog.asksaveasfilename(parent=self,initialfile='报审模板.zip',defaultextension='.zip')
        if path:
            key=self.key;self.work(lambda:('export',str(self.store.export(key,path))))
    def locate(self):
        if self.path:
            path,page=self.path,int(self.page.get())-1;self.work(lambda:('locate',(str(path),page,templates.locate_fields(path,page))))
    def save(self):
        if not self.key:return False
        try:
            self.path=self.store.save(self.key,copy.deepcopy(self.fields));self.data=templates.load(self.path);self.dirty=False;self.status.set('已保存新校准版本，历史任务保留旧版本。');return True
        except Exception as error:self.error(error);return False
    def toggle(self):
        if not self.key:return
        row=next(r for r in self.store.list() if r['id']==self.key);self.store.enable(self.key,not row['enabled'])
        if row['enabled'] and self.current and Path(self.current).parent.parent==self.path.parent.parent:self.current='';self.on_select('')
        self.reload(self.key)
    def use(self):
        if not self.path:return
        if self.busy:self.status.set('请等待当前模板操作完成');return
        row=next(r for r in self.store.list() if r['id']==self.key)
        if not row['enabled']:self.error(ValueError('请先启用该模板'));return
        if not self.fields:self.error(ValueError('请先添加并校准字段'));return
        if self.dirty and not self.save():return
        self.on_select(str(self.path));self.destroy_clean()
    def use_builtin(self):self.on_select('');self.destroy_clean()
    def poll(self):
        if self.closed:return
        while not self.events.empty():
            kind,value=self.events.get_nowait();self.busy=False
            if kind=='error':self.error(value)
            elif value[0]=='import':self.reload(value[1]);self.status.set('底稿已导入，请检查识别建议或添加字段。')
            elif value[0]=='export':self.status.set('模板包已导出并校验')
            elif value[0]=='locate':
                path,page,found=value[1]
                if self.path and str(self.path)==path:
                    existing={f['key'] for f in self.fields if f['page']==page};self.fields.extend(f for f in found if f['key'] not in existing);self.dirty=True;self.refresh_fields();self.paint();self.status.set(f'识别到{len(found)}个字段建议，请人工检查位置。')
                else:self.status.set('模板已切换，旧识别结果未应用。')
        self.timer=self.after(100,self.poll)
    def error(self,error):messagebox.showerror('模板操作未完成',str(error),parent=self)
    def close(self):
        if self.dirty and not messagebox.askyesno('尚未保存','放弃未保存的校准并关闭？',parent=self):return
        self.destroy_clean()
    def _cancel_pending(self):
        if self.closed:return
        self.closed=True;self.properties.shutdown()
        if self.timer:self.after_cancel(self.timer);self.timer=None
        if self.repaint:self.after_cancel(self.repaint);self.repaint=None
    def destroy_clean(self):
        self._cancel_pending();self.destroy()


def manage_templates(parent,on_select,current=''):
    window=TemplateDialog(parent,on_select,current);window.wait_window()

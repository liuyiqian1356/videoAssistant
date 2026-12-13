"""Lazy tool workspaces and bounded viewports, without duplicating running pages."""
import tkinter as tk
from tkinter import ttk
from . import theme


def bind_resize(widget, callback, *, add=None):
    """Run geometry mutations outside macOS's nested live-resize event loop.

    An idle callback is insufficient: Tk drains idle redraws inside native zoom.
    A bounded timer also coalesces a burst of Configure events into one layout.
    """
    pending=None
    latest=None
    def apply():
        nonlocal pending
        pending=None
        callback(latest)
    def schedule(event):
        nonlocal pending,latest
        latest=event
        if pending is None:pending=widget.after(16,apply)
    def close(event):
        nonlocal pending
        if event.widget is widget and pending is not None:
            widget.after_cancel(pending);pending=None
    widget.bind('<Configure>',schedule,add=add)
    widget.bind('<Destroy>',close,add='+')


class ScrollPage(ttk.Frame):
    def __init__(self,master,*,height=360):
        super().__init__(master)
        self.columnconfigure(0,weight=1);self.rowconfigure(0,weight=1)
        self.canvas=tk.Canvas(self,bg=theme.BG,highlightthickness=0,height=height,width=600)
        self.canvas.grid(row=0,column=0,sticky='nsew')
        self.ybar=ttk.Scrollbar(self,orient='vertical',command=self.canvas.yview)
        self.xbar=ttk.Scrollbar(self,orient='horizontal',command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.ybar.set,xscrollcommand=self.xbar.set)
        self.body=ttk.Frame(self.canvas);self.window=self.canvas.create_window(0,0,window=self.body,anchor='nw')
        bind_resize(self.body,self._layout);bind_resize(self.canvas,self._layout)
        self._closed=False;self._layout_job=None
        self._geometry=None;self._bars=(False,False)
        self.bind('<Destroy>',lambda event:self.shutdown() if event.widget is self else None,add='+')
        self.canvas.bind('<MouseWheel>',self._wheel);self.canvas.bind('<Button-4>',self._wheel);self.canvas.bind('<Button-5>',self._wheel)

    def _wheel(self,event):
        if self.ybar.winfo_ismapped():
            delta=-1 if getattr(event,'num',None)==4 else 1 if getattr(event,'num',None)==5 else -1 if event.delta>0 else 1
            self.canvas.yview_scroll(delta*2,'units');return 'break'

    def bind_content(self):
        def walk(parent):
            for child in parent.winfo_children():
                if child.winfo_class() not in ('Text','Treeview','Listbox','TCombobox','TSpinbox'):
                    child.bind('<MouseWheel>',self._wheel,add='+');child.bind('<Button-4>',self._wheel,add='+');child.bind('<Button-5>',self._wheel,add='+')
                walk(child)
        self.body.bind('<MouseWheel>',self._wheel,add='+')
        self.body.bind('<Button-4>',self._wheel,add='+')
        self.body.bind('<Button-5>',self._wheel,add='+')
        walk(self.body)
        if self._layout_job:self.after_cancel(self._layout_job)
        self._layout_job=self.after(16,self._initial_layout)

    def _initial_layout(self):
        self._layout_job=None;self._layout()

    def _layout(self,event=None):
        if self._closed:return
        cw,ch=self.canvas.winfo_width(),self.canvas.winfo_height()
        width=max(cw,self.body.winfo_reqwidth());height=max(ch,self.body.winfo_reqheight())
        # Canvas window configuration itself generates Configure/expose events.
        # Reapplying identical geometry can keep macOS's resize idle loop alive.
        if self._geometry!=(width,height):
            self._geometry=(width,height)
            self.canvas.itemconfigure(self.window,width=width,height=height)
            self.canvas.configure(scrollregion=(0,0,width,height))
        bars=(height>ch+2,width>cw+2)
        if bars[0]!=self._bars[0]:
            if bars[0]:self.ybar.grid(row=0,column=1,sticky='ns')
            else:self.ybar.grid_remove();self.canvas.yview_moveto(0)
        if bars[1]!=self._bars[1]:
            if bars[1]:self.xbar.grid(row=1,column=0,sticky='ew')
            else:self.xbar.grid_remove();self.canvas.xview_moveto(0)
        self._bars=bars

    def shutdown(self):
        self._closed=True
        if self._layout_job:
            self.after_cancel(self._layout_job);self._layout_job=None


class ToolWorkspace(ttk.Frame):
    def __init__(self,master,items,created):
        super().__init__(master,padding=(12,10))
        self.tabs=ttk.Notebook(self);self.tabs.pack(fill='both',expand=True)
        self.items=items;self.created=created;self.views={};self.holders={}
        for key,label,factory in items:
            holder=ttk.Frame(self.tabs);self.tabs.add(holder,text=label);self.holders[key]=holder
        self.tabs.bind('<<NotebookTabChanged>>',self._selected)
        self.select(items[0][0])

    def select(self,key):
        if key not in self.views:
            holder=self.holders[key]
            # WorkPanel owns its bounded settings/log split; other tools scroll
            # only if their requested geometry exceeds the available viewport.
            factory=next(f for k,_,f in self.items if k==key)
            if key in ('single','batch'):
                page=factory(holder);page.pack(fill='both',expand=True);viewport=None
            else:
                viewport=ScrollPage(holder);viewport.pack(fill='both',expand=True)
                page=factory(viewport.body);page.pack(fill='both',expand=True);viewport.bind_content()
            self.views[key]=(page,viewport);self.created(key,page)
        self.tabs.select(self.holders[key]);return self.views[key][0]

    def _selected(self,event=None):
        tab=self.tabs.select()
        key=next((k for k,h in self.holders.items() if str(h)==tab),None)
        if key:self.select(key)

    def shutdown(self):
        for page,viewport in self.views.values():
            if hasattr(page,'shutdown'):page.shutdown()
            if viewport:viewport.shutdown()

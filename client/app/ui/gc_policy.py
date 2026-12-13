"""Main-thread cyclic GC for Tk resources (CPython issue 39093).

Reference counting remains enabled; cyclic collection is scheduled by the GUI
rather than by allocations on arbitrary media worker threads.
"""
import gc
import threading


def install(root):
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError('Tk resource lifecycle requires the main thread')
    if getattr(root,'_gui_gc_installed',False):return
    root._gui_gc_installed=True
    gc.disable();gc.collect()
    root._gui_gc_job=None;root._gui_gc_closed=False
    def collect():
        root._gui_gc_job=None
        if root._gui_gc_closed:return
        gc.collect();root._gui_gc_job=root.after(3000,collect)
    def close(event):
        if event.widget is not root:return
        root._gui_gc_closed=True
        if root._gui_gc_job:root.after_cancel(root._gui_gc_job);root._gui_gc_job=None
        # Interpreter cycles can become unreachable after destroy() returns.
        # Do not restore automatic collection on arbitrary worker threads.
    root.bind('<Destroy>',close,add='+')
    root._gui_gc_job=root.after(3000,collect)

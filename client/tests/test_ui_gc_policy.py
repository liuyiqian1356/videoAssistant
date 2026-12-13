import gc
import threading
import tkinter as tk
import unittest
from app.ui import gc_policy

class GuiCollectionTests(unittest.TestCase):
    def test_cycles_are_collected_on_gui_thread_and_timer_is_cancelled(self):
        root=tk.Tk();root.withdraw();gc_policy.install(root);collected=[]
        class Resource:
            def __del__(self):collected.append(threading.get_ident())
        def worker():
            value=Resource();value.cycle=value
            for _ in range(5000):x=[];x.append(x)
        task=threading.Thread(target=worker);task.start();task.join()
        self.assertFalse(collected);self.assertFalse(gc.isenabled())
        root.after(0,gc.collect);root.update()
        self.assertEqual(collected,[threading.get_ident()])
        job=root._gui_gc_job;root.destroy()
        self.assertNotIn(job,root.tk.call('after','info'));gc.collect()

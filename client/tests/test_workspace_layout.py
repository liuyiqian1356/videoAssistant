"""User-visible layout, navigation identity and dependent delivery controls."""
import tkinter as tk
import unittest
import time
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from app import works
from app.ui import theme
from app.ui.shell import Shell


class WorkspaceLayoutTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.errors=[]
        self.root.report_callback_exception=lambda *error:self.errors.append(error)
        theme.apply(self.root)
        self.root.geometry('1180x780+80+80')
        self.patch = patch('app.ui.work_panel.settings_store.load', return_value={})
        self.patch.start()
        self.shell = Shell(self.root)
        self.shell.show('single')
        self.work = self.shell._pages['single']
        self.settle()

    def settle(self):
        for _ in range(12):
            self.root.update();time.sleep(.02)

    def tearDown(self):
        self.shell.shutdown()
        self.root.destroy()
        self.patch.stop()
        self.assertEqual(self.errors,[])

    def test_small_window_keeps_logs_and_actions_visible_and_reflows_input(self):
        for width, height in ((1180,780),(980,680),(1180,780)):
            self.root.geometry(f'{width}x{height}')
            self.settle()
            bottom=self.root.winfo_rooty()+self.root.winfo_height()
            self.assertLess(self.work.run_btn.winfo_rooty()+self.work.run_btn.winfo_height(),bottom)
            for log in (self.work.main_log,self.work.delivery_log):
                self.assertGreaterEqual(log.winfo_height(),55)
                self.assertLess(log.winfo_rooty()+log.winfo_height(),self.work.run_btn.winfo_rooty())
            self.assertEqual(self.work._source_wide,self.work.source_tab.canvas.winfo_width()>=790)
            self.assertFalse(self.work.source_tab.xbar.winfo_ismapped())
            self.assertTrue(all(button.winfo_ismapped() for button in self.shell._nav.values()))

    def test_completed_work_remains_responsive_through_resize_and_log_backlog(self):
        self.work._running=True
        for i in range(500):
            self.work._queue.put(('log',('test','delivery',f'日志 {i} '+('素材路径 '*30))))
        self.work._queue.put(('log',('test','delivery','截图失败：素材不存在')))
        self.work._queue.put(('done',(1,0)))
        self.work._drain()
        deadline=time.monotonic()+8
        turns=0
        while (self.work._running or not self.work._queue.empty()) and time.monotonic()<deadline:
            self.root.update();time.sleep(.01);turns+=1
        self.assertFalse(self.work._running)
        self.assertTrue(self.work._queue.empty())
        text=self.work.delivery_log.get('1.0','end')
        self.assertIn('日志 499',text)
        self.assertEqual(text.count('截图失败：素材不存在'),1)
        self.assertTrue(self.work.delivery_log.tag_ranges('log_error'))
        self.assertGreater(turns,0)
        for width,height in ((1400,900),(980,680),(1180,780))*3:
            self.root.geometry(f'{width}x{height}');self.settle()
            page=self.work.source_tab
            page._layout();self.settle()
            with patch.object(page.canvas,'itemconfigure',wraps=page.canvas.itemconfigure) as configure:
                for _ in range(10):page._layout()
                self.assertEqual(configure.call_count,0)
        self.assertEqual(str(self.work.run_btn['state']),'normal')

    @unittest.skipUnless(sys.platform=='darwin','macOS native window zoom')
    def test_native_zoom_returns_to_event_loop_after_completion(self):
        # A frozen native resize never returns to Python's after() watchdog.
        # Isolate it so an external timeout can fail the test and kill the child.
        code='''
import tkinter as tk
from unittest.mock import patch
from app.ui import theme
from app.ui.shell import Shell
root=tk.Tk();theme.apply(root);root.geometry('1180x780')
with patch('app.ui.work_panel.settings_store.load',return_value={}):
    shell=Shell(root);shell.show('single')
work=shell._pages['single'];work._running=True
for i in range(100):
    work._queue.put(('log',('test','delivery','素材路径 '+('参考.png '*50))))
work._queue.put(('done',(1,0)));work._drain()
count=0
def zoom():
    global count
    root.state('normal' if count%2 else 'zoomed');count+=1
    if count<8:root.after(150,zoom)
    else:root.after(200,finish)
def finish():
    assert not work._running and work._queue.empty()
    shell.show('batch');shell.show('single')
    assert str(work.run_btn['state'])=='normal'
    shell.shutdown();root.destroy()
root.after(500,zoom);root.mainloop()
assert count==8
'''
        subprocess.run([sys.executable,'-c',code],cwd=Path(__file__).resolve().parents[1],
                       capture_output=True,text=True,encoding='utf-8',errors='replace',
                       timeout=20,check=True)

    def test_switching_tools_keeps_one_instance_and_input_state(self):
        self.work.title_var.set('未完成的填写')
        self.shell.show('batch');batch=self.shell._pages['batch']
        self.shell.show('single')
        self.assertIs(self.shell._pages['single'],self.work)
        self.assertEqual(self.work.title_var.get(),'未完成的填写')
        self.shell.show('batch');self.assertIs(self.shell._pages['batch'],batch)
        self.assertEqual(self.shell._current,'deliver')
        self.assertEqual(len(self.shell._nav),9)
        self.assertNotIn('highlights',self.shell._pages)  # Unvisited tools stay lazy.

    def test_cost_template_is_separate_from_merge_and_can_be_scrolled_into_view(self):
        self.work.cost_var.set(True)
        self.work.config_tabs.select(self.work.delivery_tab)
        self.settle()
        self.assertIs(self.work.cost_template_row.master,self.work.delivery_tab.body)
        self.assertIsNot(self.work.merge_frame.master,self.work.delivery_tab.body)
        self.work.delivery_tab.canvas.yview_moveto(1)
        self.settle()
        row=self.work.cost_template_row
        canvas=self.work.delivery_tab.canvas
        self.assertGreaterEqual(row.winfo_rooty(),canvas.winfo_rooty())
        self.assertLessEqual(row.winfo_rooty()+row.winfo_height(),canvas.winfo_rooty()+canvas.winfo_height())
        self.work.config_tabs.select(self.work.merge_tab)
        self.work.full_series_var.set(True)
        self.work.config_tabs.select(self.work.delivery_tab)
        self.assertTrue(self.work.cost_var.get())
        self.assertTrue(self.work.full_series_var.get())

    def test_delivery_options_fit_without_scrolling_in_supported_window_sizes(self):
        self.work.config_tabs.select(self.work.delivery_tab)
        for width,height in ((1180,780),(980,680)):
            self.root.geometry(f'{width}x{height}')
            for cost in (False,True):
                self.work.cost_var.set(cost);self.settle()
                view=self.work.delivery_tab;canvas=view.canvas
                self.assertFalse(view.xbar.winfo_ismapped())
                self.assertFalse(view.ybar.winfo_ismapped())
                for control in self.work._delivery_checks+([self.work.cost_template_row] if cost else []):
                    self.assertGreaterEqual(control.winfo_rooty(),canvas.winfo_rooty())
                    self.assertLessEqual(control.winfo_rooty()+control.winfo_height(),canvas.winfo_rooty()+canvas.winfo_height())
                    self.assertLessEqual(control.winfo_rootx()+control.winfo_width(),canvas.winfo_rootx()+canvas.winfo_width())

    def test_scan_hides_irrelevant_tabs_without_resetting_delivery(self):
        self.work.config_tabs.select(self.work.merge_tab)
        self.work.task_var.set(works.TASK_SCAN)
        self.settle()
        self.assertEqual(self.work.config_tabs.tab(self.work.merge_tab,'state'),'hidden')
        self.assertEqual(self.work.config_tabs.tab(self.work.delivery_tab,'state'),'hidden')
        self.assertEqual(self.work.config_tabs.select(),str(self.work.source_tab))
        self.work.task_var.set(works.TASK_VIDEO)
        self.assertEqual(self.work.config_tabs.tab(self.work.delivery_tab,'state'),'normal')
        self.assertTrue(self.work.poster_var.get())

    def test_transcript_is_child_of_rail_delivery(self):
        self.work.rail_transcript_var.set(True)
        self.assertTrue(self.work.rails_var.get())
        self.work.rails_var.set(False)
        self.assertFalse(self.work.rail_transcript_var.get())

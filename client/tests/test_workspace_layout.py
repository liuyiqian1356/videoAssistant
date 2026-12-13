"""User-visible layout, navigation identity and dependent delivery controls."""
import tkinter as tk
import unittest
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
        for _ in range(4): self.root.update()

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

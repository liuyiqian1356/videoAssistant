import tkinter as tk
import unittest
from unittest.mock import patch
from app.ui.work_panel import WorkPanel
from app.ui import theme

class MergeInputTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw();theme.apply(self.root)
        with patch('app.ui.work_panel.settings_store.load',return_value={}):self.panel=WorkPanel(self.root)
    def tearDown(self):
        self.panel.shutdown();self.root.destroy()
    def test_numeric_entries_edit_and_reject_non_integer_characters(self):
        self.panel.full_series_var.set(True)
        entry=self.panel.long_segment_box
        self.assertEqual(entry.winfo_class(),'TEntry')
        entry.delete(0,'end');entry.insert(0,'1')
        self.assertEqual(self.panel.min_tail_var.get(),'2')
        entry.insert('end','80');self.assertEqual(entry.get(),'180')
        entry.insert('end','x');self.assertEqual(entry.get(),'180')
        entry.delete(0,'end');entry.insert(0,'2.5');self.assertEqual(entry.get(),'')
        with self.assertRaises(ValueError):self.panel._segment_values()
        self.panel.full_series_var.set(False)
        self.assertEqual(self.panel._segment_values(),(2,2))
    def test_modes_remain_mutually_exclusive_and_fields_follow_selection(self):
        self.panel.full_series_var.set(True)
        self.assertEqual(str(self.panel.long_segment_box.cget('state')),'normal')
        self.panel.merge_episodes_var.set(True)
        self.assertFalse(self.panel.full_series_var.get())
        self.assertEqual(str(self.panel.long_segment_box.cget('state')),'disabled')
        self.assertEqual(str(self.panel.merge_group_box.cget('state')),'normal')
    def test_tail_clamps_on_focus_completion_and_keeps_empty_until_validation(self):
        self.panel.full_series_var.set(True)
        self.panel.long_segment_var.set('10');self.panel.min_tail_var.set('7')
        self.panel.long_segment_var.set('2')
        self.assertEqual(self.panel.min_tail_var.get(),'7')
        self.panel._sync_tail_bounds()
        self.assertEqual(self.panel._segment_values(),(2,2))

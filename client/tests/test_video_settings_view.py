import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch
from app.ui import theme
from app.ui.video_settings_dialog import edit_video_settings,FIELDS
from app.dedup.processor import VideoSettings,SMART

class VideoSettingsViewTests(unittest.TestCase):
    def test_cards_ticks_and_save_preserve_hidden_merge_settings(self):
        root=tk.Tk();root.withdraw();theme.apply(root);errors=[];seen=[]
        root.report_callback_exception=lambda *args:errors.append(args)
        def walk(widget):
            yield widget
            for child in widget.winfo_children():yield from walk(child)
        def inspect():
            win=next(w for w in root.winfo_children() if isinstance(w,tk.Toplevel))
            try:
                widgets=list(walk(win))
                notebook=next(w for w in widgets if isinstance(w,ttk.Notebook))
                self.assertEqual([notebook.tab(t,'text') for t in notebook.tabs()],['画质增强','裁剪与变速','编码与字幕','智能重切'])
                checks=[w for w in widgets if isinstance(w,ttk.Checkbutton)]
                self.assertEqual(len(checks),4)
                self.assertTrue(all(w.cget('style')=='Card.TCheckbutton' for w in checks))
                for page in notebook.tabs():notebook.select(page);win.update_idletasks()
                entries=[w for w in widgets if isinstance(w,(ttk.Entry,ttk.Combobox))]
                self.assertEqual(len(entries),len(FIELDS)+5)
                seen.append(True)
                next(w for w in widgets if isinstance(w,ttk.Button) and w.cget('text')=='保存设置').invoke()
            except Exception as error:
                errors.append(error);win.destroy()
        try:
            base=VideoSettings(merge_full_series=True,long_video_segment_minutes=7,long_video_min_tail_minutes=2,smart_retime=True,retime_max_cut_seconds=4,retime_whisper_model='base')
            root.after(120,inspect)
            result=edit_video_settings(root,SMART,base)
            self.assertEqual(errors,[]);self.assertEqual(seen,[True])
            self.assertIsNotNone(result);self.assertTrue(result.merge_full_series)
            self.assertEqual(result.long_video_segment_minutes,7)
            self.assertEqual(result.long_video_min_tail_minutes,2)
            self.assertTrue(result.smart_retime);self.assertEqual(result.retime_max_cut_seconds,4);self.assertEqual(result.retime_whisper_model,'base')
        finally:root.destroy()

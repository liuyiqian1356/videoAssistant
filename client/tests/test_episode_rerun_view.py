import dataclasses
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch
from app.works import WorkRequest,MODE_NORMAL
from app.dedup.processor import VideoSettings
from app.delivery_repair import Journal
from app.ui import theme
from app.ui.episode_rerun_dialog import choose_episode


class EpisodeDialogTests(unittest.TestCase):
    def test_dialog_displays_final_segment_and_confirms_exact_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            root=tk.Tk();root.withdraw();theme.apply(root);path=Path(folder);source=path/'source';source.mkdir()
            req=WorkRequest(source,path,'title',mode=MODE_NORMAL,video_settings=VideoSettings(merge_full_series=True))
            journal=Journal(path/'.delivery-state.json',req);pieces=[]
            for n in (1,2):
                p=path/f'segment{n}.mp4';p.write_bytes(b'fixture');pieces.append(p)
            journal.record('video:full-series-segments','video','segments',video=path/'mother.mp4',pieces=pieces)
            captured=[]
            def walk(widget):
                yield widget
                for child in widget.winfo_children():yield from walk(child)
            def click():
                win=next(w for w in root.winfo_children() if isinstance(w,tk.Toplevel))
                box=next(w for w in walk(win) if isinstance(w,ttk.Combobox));box.set('2');box.event_generate('<<ComboboxSelected>>')
                btn=next(w for w in walk(win) if isinstance(w,ttk.Button) and w.cget('text')=='开始此集重跑');btn.invoke()
            root.after(100,click)
            try:
                with patch('app.ui.episode_rerun_dialog.messagebox.askyesno',side_effect=lambda title,text,**kw:captured.append(text) or True):
                    result=choose_episode(root,journal)
                self.assertEqual(result[0],2);self.assertEqual(result[1]['mode'],MODE_NORMAL);self.assertEqual(result[1]['settings']['speed'],1)
                self.assertIn('第 2 集',captured[0]);self.assertFalse(result[1]['fresh_vision'])
            finally:root.destroy()

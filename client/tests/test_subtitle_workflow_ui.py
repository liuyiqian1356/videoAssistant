import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch
from app.ui import theme
from app.ui.subtitle_panel import SubtitlePanel


class SubtitleWorkflowViewTests(unittest.TestCase):
    def test_prepare_routes_burn_to_clean_base_and_rewrite_requires_confirmation(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'source.mp4';source.write_bytes(b'fixture')
            prepared=dict(subtitlePrepared=True,source=str(source),renderSource=str(source.parent/'clean.mp4'),sourceSHA256='fixture',workspace=folder,cues=[dict(start=0,end=1,text='原文')])
            root=tk.Tk();theme.apply(root);root.withdraw();panel=SubtitlePanel(root)
            try:
                panel.video.set(str(source))
                with patch('app.ui.subtitle_panel.workflow.prepare',return_value=prepared):
                    panel.prepare_workflow()
                    until=time.monotonic()+3
                    while panel.running and time.monotonic()<until:root.update();time.sleep(.01)
                self.assertEqual(panel.prepared,prepared);self.assertEqual(panel.cues[0].text,'原文')
                target=source.parent/'字幕.mp4'
                with patch('app.ui.subtitle_panel.filedialog.asksaveasfilename',return_value=str(target)),patch('app.ui.subtitle_panel.workflow.burn_prepared',return_value=target) as burn:
                    panel.burn()
                    until=time.monotonic()+3
                    while panel.running and time.monotonic()<until:root.update();time.sleep(.01)
                    self.assertEqual(burn.call_args.args[0],prepared)
                result=dict(subtitleRewrite=True,original=prepared['cues'],cues=[dict(start=0,end=1,text='草稿')],route='test',requiresApproval=True)
                def click(label):
                    def children(widget):
                        for child in widget.winfo_children():
                            yield child;yield from children(child)
                    for widget in children(root):
                        if widget.winfo_class()=='TButton' and widget.cget('text')==label:widget.invoke();return
                    root.after(20,lambda:click(label))
                root.after(50,lambda:click('保留原文'));panel.review_rewrite(result)
                self.assertEqual(panel.cues[0].text,'原文')
                root.after(50,lambda:click('确认采用草稿'));panel.review_rewrite(result)
                self.assertEqual(panel.cues[0].text,'草稿')
                self.assertTrue((source.parent/'source-字幕工作'/'已确认改写.json').is_file())
            finally:panel.shutdown();root.destroy()

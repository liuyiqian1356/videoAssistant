import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch
from app.ui import theme
from app.ui.shell import Shell


class CreativeViewsTests(unittest.TestCase):
    def test_new_pages_navigation_editing_and_clean_shutdown(self):
        with tempfile.TemporaryDirectory() as d,patch('app.report_settings.directory',return_value=Path(d)),patch('app.ui.shell.gate.expiry_text',return_value='test'):
            root=tk.Tk();theme.apply(root);root.geometry('1180x780');root.withdraw();shell=Shell(root)
            try:
                shell.show('highlights');panel=shell._pages['highlights']
                self.assertFalse(panel.ai.get());self.assertEqual(panel.count.get(),'6')
                panel.timeline=[dict(role='hook',source='/tmp/v.mp4',start=0,end=2),dict(role='body',source='/tmp/v.mp4',start=2,end=4)]
                panel.refresh_queue();panel.queue_box.selection_set(0);panel.move(1)
                self.assertEqual(panel.timeline[1]['role'],'hook')
                from app import highlight
                source=Path(d)/'source.mp4';source.write_bytes(b'fixture')
                row=dict(source=str(source),fingerprint=highlight.fingerprint(source),sourceDuration=20,start=0,end=3,role='hook',score=80,reason='test',scoreSource='local')
                panel.timeline=[row];panel.candidates=[row];panel.output.set(d)
                project=Path(d)/'project.json'
                with patch('app.ui.highlight_panel.filedialog.asksaveasfilename',return_value=str(project)):panel.save_project()
                panel.timeline=[];panel.candidates=[]
                with patch('app.ui.highlight_panel.filedialog.askopenfilename',return_value=str(project)):panel.load_project()
                self.assertEqual(len(panel.timeline),1);self.assertEqual(len(panel.tree.get_children()),1)
                shell.show('report_proof');report=shell._pages['report_proof'];report.vars['institution'].set('测试机构');report.save()
                self.assertIn('已保存',report.status.get())
                self.assertTrue(report.include_videos.get());report.folder.set(d)
                (Path(d)/'简介.txt').write_text('测试',encoding='utf-8')
                report.submission(check_only=True)
                import time
                deadline=time.monotonic()+3
                while report.running and time.monotonic()<deadline:
                    root.update();time.sleep(.01)
                self.assertFalse(report.running)
                self.assertIn('简介.txt',[report.materials_tree.item(key,'text') for key in report.materials_tree.get_children()])
                self.assertIn('检查完成',report.status.get())
                shell.show('single');work=shell._pages['single'];self.assertFalse(work.proof_var.get())
                root.update_idletasks()
            finally:shell.shutdown();root.destroy()

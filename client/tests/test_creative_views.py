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
                from app.task_center import Registry
                registry=Registry(Path(d)/'tasks.db')
                with patch('app.ui.task_center_panel.task_center.default_registry',return_value=registry):
                    shell.show('tasks')
                from app.works import WorkRequest
                task=registry.enqueue(WorkRequest(Path(d),Path(d)/'out','历史测试'))
                tasks=shell._pages['tasks'];tasks.refresh();tasks.table.selection_set(task);tasks.detail()
                self.assertEqual(tasks.table.item(task,'values')[0],'历史测试')
                self.assertEqual(str(tasks.resume_btn.cget('state')),'normal')
                shell.show('subtitles');subs=shell._pages['subtitles'];subs.add_cue();subs.tree.selection_set('0');subs.select()
                subs.text.delete('1.0','end');subs.text.insert('1.0','校对字幕');subs.update_cue()
                self.assertEqual(subs.cues[0].text,'校对字幕');subs.offset.set('.5');subs.shift();self.assertEqual(subs.cues[0].start,.5)
                for key in ('rails','reorder','audio_separation'):
                    shell.show(key)
                    self.assertFalse(shell._pages[key].running)
                shell.show('single');work=shell._pages['single'];self.assertFalse(work.proof_var.get())
                self.assertFalse(work.rails_var.get());self.assertFalse(work.rail_transcript_var.get())
                root.update_idletasks()
            finally:shell.shutdown();root.destroy()

import copy
import dataclasses
import tempfile
import time
import tkinter as tk
from tkinter import ttk
import types
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from app import works,task_center,batch_queue,processing_schemes as schemes,report_templates as templates
from app.ui import theme
from app.ui.work_panel import WorkPanel
from app.ui.task_center_panel import TaskCenterPanel
from app.ui.template_dialog import TemplateDialog
from app.ui.scheme_dialog import manage_schemes
from app.dedup.processor import VideoSettings

class Release120ViewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.folder=Path(self.temp.name)
        self.root=tk.Tk();self.root.withdraw();theme.apply(self.root);self.errors=[]
        self.root.report_callback_exception=lambda *error:self.errors.append(error)
        self.patches=[patch('app.ui.work_panel.settings_store.load',return_value={}),patch('app.ui.work_panel.settings_store.save')]
        for p in self.patches:p.start()
    def tearDown(self):
        self.root.destroy()
        for p in reversed(self.patches):p.stop()
        self.assertEqual(self.errors,[])
    def test_scheme_reused_across_single_batch_keeps_directories_and_merge_exclusion(self):
        first=WorkPanel(self.root);second=WorkPanel(self.root,batch=True)
        try:
            first.full_series_var.set(True);first.long_segment_var.set('3');first.min_tail_var.set('1')
            first.rail_transcript_var.set(True);first.video_settings[first.mode_var.get()]=VideoSettings(smart_retime=True)
            value=first._capture_scheme();second.in_var.set('/tmp/我的原目录');second.out_var.set('/tmp/我的交付目录')
            second._apply_scheme(value)
            self.assertEqual(second.in_var.get(),'/tmp/我的原目录');self.assertEqual(second.out_var.get(),'/tmp/我的交付目录')
            self.assertTrue(second.full_series_var.get());self.assertFalse(second.merge_episodes_var.get())
            self.assertTrue(second.rails_var.get());self.assertTrue(second.rail_transcript_var.get())
            self.assertEqual(second._segment_values(),(3,1));self.assertTrue(second.video_settings[second.mode_var.get()].smart_retime)
        finally:first.shutdown();second.shutdown()
    def test_scheme_dialog_applies_selected_recipe(self):
        store=schemes.Store(self.folder/'schemes.db')
        value=dict(schema=schemes.SCHEMA,name='试验方案',mode=works.MODE_NORMAL,settings=dataclasses.asdict(VideoSettings()),options={})
        key=store.save(value);applied=[]
        def choose():
            window=next(w for w in self.root.winfo_children() if isinstance(w,tk.Toplevel))
            def walk(w):
                yield w
                for c in w.winfo_children():yield from walk(c)
            controls=list(walk(window));next(w for w in controls if isinstance(w,ttk.Treeview)).selection_set(key)
            next(w for w in controls if isinstance(w,ttk.Button) and w.cget('text')=='应用选中方案').invoke()
        with patch('app.processing_schemes.Store',return_value=store):
            self.root.after(100,choose);manage_schemes(self.root,lambda:value,applied.append)
        self.assertEqual(applied,[value])
    def test_template_drag_saves_new_version_without_changing_old_background(self):
        image=self.folder/'base.png';Image.new('RGB',(700,990),'white').save(image)
        store=templates.Store(self.folder/'library');key=store.import_file(image,'模板')
        old=store.save(key,[templates.field('title',x=.1,y=.1,width=.5,height=.08)])
        self.root.deiconify();self.root.update()
        dialog=TemplateDialog(self.root,lambda _:None,store=store)
        try:
            dialog.library.selection_set(key);dialog.select_template();self.root.update()
            self.assertIsNotNone(dialog.photo)
            dialog.geometry('980x680');self.root.update()
            def walk(widget):
                yield widget
                for child in widget.winfo_children():yield from walk(child)
            for button in (w for w in walk(dialog) if isinstance(w,ttk.Button) and w.cget('text') in ('保存校准版本','选用当前模板')):
                self.assertLessEqual(button.winfo_rooty()+button.winfo_height(),dialog.winfo_rooty()+dialog.winfo_height())
            self.assertTrue(dialog.properties.ybar.winfo_ismapped())
            dialog.paint()
            w,h=dialog.page_size;ox,oy=dialog.offset
            dialog.press(types.SimpleNamespace(x=ox+.2*w,y=oy+.13*h))
            dialog.motion(types.SimpleNamespace(x=ox+.3*w,y=oy+.23*h))
            self.assertTrue(dialog.dirty);self.assertAlmostEqual(dialog.fields[0]['x'],.2,delta=.01)
            self.assertTrue(dialog.save());self.assertNotEqual(dialog.path,old)
            self.assertEqual(templates.load(old)['fields'][0]['x'],.1)
        finally:dialog.destroy_clean()
    def test_task_center_can_resume_an_entire_saved_batch(self):
        src=self.folder/'input';src.mkdir();(src/'视频.mp4').write_bytes(b'fixture')
        registry=task_center.Registry(self.folder/'tasks.db')
        req=works.WorkRequest(src,self.folder/'out','队列作品',mode=works.MODE_NORMAL,generated_synopsis='简介')
        batch=batch_queue.enqueue([req],registry=registry);task=batch_queue.get(batch,registry=registry)['tasks'][0]['id']
        panel=TaskCenterPanel(self.root,registry=registry)
        try:
            panel.table.selection_set(task);panel.detail()
            self.assertEqual(str(panel.batch_btn.cget('state')),'normal')
            with patch('app.works.run_work',return_value=(1,0)):
                panel.start_batch();deadline=time.monotonic()+3
                while panel._worker.is_alive() and time.monotonic()<deadline:self.root.update();time.sleep(.01)
                panel.poll()
            self.assertEqual(batch_queue.get(batch,registry=registry)['status'],'complete')
            self.assertEqual(str(panel.batch_btn.cget('state')),'disabled')
        finally:panel.shutdown()

    def test_manual_refresh_cancels_old_deferred_callback_before_rescheduling(self):
        from app.ui.source_scan_panel import SourceScanPanel
        def jobs(widget,name):
            commands={c for c in widget._tclCommands or [] if c.endswith(name)}
            return {job for job in self.root.tk.call('after','info') if self.root.tk.call('after','info',job)[0] in commands}
        image=self.folder/'refresh.png';Image.new('RGB',(300,400),'white').save(image)
        store=templates.Store(self.folder/'refresh-library');key=store.import_file(image,'刷新测试')
        dialog=TemplateDialog(self.root,lambda _:None,store=store)
        dialog.library.selection_set(key);dialog.select_template()
        dialog.schedule_paint();self.assertEqual(len(jobs(dialog,'paint')),1)
        dialog.paint();self.assertFalse(jobs(dialog,'paint'))
        dialog.destroy_clean()
        registry=task_center.Registry(self.folder/'refresh-tasks.db')
        panel=TaskCenterPanel(self.root,registry=registry)
        try:
            for _ in range(3):panel.poll()
            self.assertEqual(len(jobs(panel,'poll')),1)
            panel.shutdown();self.assertFalse(jobs(panel,'poll'))
        finally:panel.destroy()
        scan=SourceScanPanel(self.root,on_use=lambda *_:None,on_slice=lambda *_:None)
        try:
            scan._scanning=True
            for _ in range(3):scan._poll_scan()
            self.assertEqual(len(jobs(scan,'_poll_scan')),1)
            scan.shutdown();self.assertFalse(jobs(scan,'_poll_scan'))
        finally:scan.destroy()

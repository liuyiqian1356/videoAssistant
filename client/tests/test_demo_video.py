import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app.demo_video import build_tour
from app.works import WorkRequest, _run_deliverables, MODE_SCENES_OCR
from app.delivery_repair import Journal,repair_pending

class DemoTests(unittest.TestCase):
    def test_default_disabled_and_tour_bounded(self):
        req=WorkRequest(Path('in'),Path('out'),'title')
        self.assertFalse(req.deliver_demo_video)
        episodes=[{'shots':[dict(startMs=0,endMs=4000,clipPath='clip.mp4')]*2} for _ in range(50)]
        steps,duration=build_tour(episodes)
        self.assertLessEqual(duration,120)
        self.assertTrue(any(step['kind']=='scripts' for step in steps))
        self.assertEqual(len([s for s in steps if s['kind']=='clip']),6)
        self.assertEqual(steps[0]['start'],0)
        self.assertEqual(duration,steps[-1]['start']+steps[-1]['seconds'])

    def test_unselected_never_starts_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            req=WorkRequest(Path(tmp),Path(tmp),'title',mode=MODE_SCENES_OCR,
                deliver_report=False,deliver_engineering=False,deliver_storyboard=False)
            with patch('app.demo_video.export_demo') as demo:
                _run_deliverables(req,[],Path(tmp),lambda *_:None,lambda:False)
            demo.assert_not_called()

    def test_html_and_video_have_independent_failures_and_repairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);page=out/'制作工作台.html';page.write_text('HTML',encoding='utf-8')
            req=WorkRequest(out,out,'title',mode=MODE_SCENES_OCR,deliver_report=False,
                deliver_poster=False,deliver_engineering=False,deliver_storyboard=False,
                deliver_workbench=True,deliver_demo_video=True)
            journal=Journal(out/'.delivery-state.json',req)
            with patch('app.demo_video.export_workbench',return_value=page),patch('app.demo_video.export_demo',side_effect=RuntimeError('录制失败')):
                _run_deliverables(req,[],out,lambda *_:None,lambda:False,journal=journal)
            self.assertEqual(journal.data['steps']['html-workbench']['status'],'complete')
            self.assertEqual([key for key,_ in journal.failures],['demo-video'])
            with patch('app.demo_video.export_workbench',side_effect=AssertionError('不要重做HTML')),patch('app.demo_video.export_demo'):
                self.assertEqual(repair_pending(journal.path,lambda *_:None),0)
            journal=Journal(journal.path)
            journal.record('html-workbench','html-workbench','HTML工作台',error='页面写入失败')
            with patch('app.demo_video.export_demo',side_effect=AssertionError('不要重录视频')),patch('app.demo_video.export_workbench',return_value=page) as html:
                self.assertEqual(repair_pending(journal.path,lambda *_:None),0)
                html.assert_called_once()

    def test_html_only_never_starts_video_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            req=WorkRequest(out,out,'title',mode=MODE_SCENES_OCR,deliver_report=False,
                deliver_poster=False,deliver_engineering=False,deliver_storyboard=False,deliver_workbench=True)
            with patch('app.demo_video.export_workbench') as html,patch('app.demo_video.export_demo') as video:
                _run_deliverables(req,[],out,lambda *_:None,lambda:False)
                html.assert_called_once();video.assert_not_called()

    def test_failure_only_retries_demo_and_clears_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            req=WorkRequest(out,out,'title',mode=MODE_SCENES_OCR,
                deliver_report=False,deliver_engineering=False,deliver_storyboard=False,deliver_demo_video=True)
            journal=Journal(out/'.delivery-state.json',req)
            with patch('app.demo_video.export_demo',side_effect=RuntimeError('page failed')):
                _run_deliverables(req,[],out,lambda *_:None,lambda:False,journal=journal)
            self.assertEqual(journal.failures[0][0],'demo-video')
            with patch('app.demo_video.export_demo') as demo,patch('app.works.process_video',side_effect=AssertionError('no rerender')):
                self.assertEqual(repair_pending(journal.path,lambda *_:None),0)
                demo.assert_called_once()

    def test_demo_waits_for_assets_and_script_without_blocking_asset_worker(self):
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);asset_done=threading.Event();events=[]
            req=WorkRequest(out,out,'title',mode=MODE_SCENES_OCR,deliver_report=False,
                deliver_poster=False,deliver_engineering=False,deliver_storyboard=True,
                deliver_assets=True,deliver_demo_video=True)
            def script(*args,**kwargs):
                if not asset_done.wait(3):raise AssertionError('asset worker blocked')
                events.append('script')
            def assets(*args,**kwargs):events.append('assets');asset_done.set()
            def demo(*args,**kwargs):
                self.assertIn('assets',events);self.assertIn('script',events);events.append('demo')
            with patch('app.works._deliver_ai_storyboard',side_effect=script),patch('app.asset_library.export_assets',side_effect=assets),patch('app.demo_video.export_demo',side_effect=demo),patch('app.ai_storyboard.routing.vision_client',return_value=None):
                _run_deliverables(req,[],out,lambda *_:None,lambda:False)
            self.assertEqual(events,['assets','script','demo'])

    def test_script_failure_still_exports_existing_workbench_materials(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            req=WorkRequest(out,out,'title',mode=MODE_SCENES_OCR,deliver_report=False,
                deliver_poster=False,deliver_engineering=False,deliver_storyboard=True,deliver_demo_video=True)
            with patch('app.works._deliver_ai_storyboard',side_effect=RuntimeError('脚本服务不可用')),patch('app.demo_video.export_demo') as demo:
                _run_deliverables(req,[],out,lambda *_:None,lambda:False)
            demo.assert_called_once()

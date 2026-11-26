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
        episodes=[{'shots':[dict(startMs=0,endMs=4000)]*2} for _ in range(50)]
        steps,duration=build_tour(episodes)
        self.assertLessEqual(duration,90)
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

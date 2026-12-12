import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from app import works
from app.delivery_repair import Journal,repair_pending


class CreativeIntegrationTests(unittest.TestCase):
    def test_video_proof_is_finalized_only_after_video_and_delivery(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);video=root/'input.mp4';video.write_bytes(b'fixture');events=[]
            req=works.WorkRequest(root,root/'out','title',mode=works.MODE_NORMAL,generated_synopsis='简介',
                deliver_report=False,deliver_storyboard=False,deliver_engineering=False,deliver_clips=False,deliver_proof=True)
            def process(*a,**k):events.append('video');return root/'finished.mp4'
            def proof(*a,**k):self.assertIn('video',events);self.assertIn('delivery',events);events.append('proof')
            def impl(*a,**k):events.append('delivery');return (1,0)
            with patch.object(works,'executable',return_value='ffmpeg'),patch.object(works,'process_video',side_effect=process),patch.object(works,'_run_deliverables_impl',side_effect=impl),patch('app.proof_package.build_proof',side_effect=proof):
                works.run_work(req,lambda *_:None)
            self.assertEqual(events.count('proof'),1)
            self.assertEqual(events[-1],'proof')

    def test_proof_failure_can_repair_without_processing_video(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);req=works.WorkRequest(root,root,'title',deliver_proof=True)
            journal=Journal(root/'.delivery-state.json',req);journal.record('proof-package','proof-package','证明包',error='zip fail')
            with patch('app.proof_package.build_proof') as proof,patch.object(works,'process_video',side_effect=AssertionError('video must not rerun')):
                self.assertEqual(repair_pending(journal.path,lambda *_:None),0)
                self.assertEqual(proof.call_count,1)

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from app import highlight
from app.media_tools import executable
from app.dedup.processor import probe,ProcessingCancelled,validate_av_timeline


class HighlightTests(unittest.TestCase):
    def test_selection_has_bounds_nonoverlap_and_black_rejection(self):
        features=[dict(at=i*2+1,motion=(i%7)*10,audio=i%3,detail=30+i%5,light=80) for i in range(60)]
        rows=highlight.rank_windows(features,120,12,6)
        self.assertTrue(rows);self.assertLessEqual(len(rows),6)
        for a in rows:
            self.assertGreaterEqual(a['start'],0);self.assertLessEqual(a['end'],120)
            for b in rows:
                if a is not b:self.assertLessEqual(max(0,min(a['end'],b['end'])-max(a['start'],b['start'])),1.8+.001)
        self.assertEqual(highlight.rank_windows([dict(at=1,motion=0,audio=0,detail=0,light=0)],2,2,1),[])

    def test_cancellable_pipe_does_not_wait_for_child(self):
        start=time.monotonic()
        with self.assertRaises(ProcessingCancelled):list(highlight._blocks([sys.executable,'-c','import time;time.sleep(10)'],100,lambda:True,30))
        self.assertLess(time.monotonic()-start,3)

    def test_real_analysis_cache_and_hook_export_stay_in_sync(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'源视频.mp4'
            subprocess.run([executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc2=s=160x96:r=15:d=8','-f','lavfi','-i','sine=frequency=800:duration=8','-c:v','libx264','-c:a','aac',str(source)],check=True,capture_output=True)
            rows=highlight.analyze(source,root/'cache',2,2)
            self.assertTrue(rows)
            items=rows[:1]+[dict(rows[-1],start=4,end=6,role='body')]
            target=highlight.export_timeline(items,root/'钩子成片.mp4')
            info=probe(target);validate_av_timeline(info);self.assertAlmostEqual(info['duration'],4,delta=.2)
            self.assertEqual(len(json.loads(target.with_suffix('.timeline.json').read_text())['items']),2)
            batch=highlight.export_candidates(items,root/'高光候选')
            self.assertEqual(len(batch),2)
            for entry in batch:
                validate_av_timeline(probe(root/'高光候选'/entry['file']))
                self.assertTrue((root/'高光候选'/entry['cover']).is_file())
            source.write_bytes(source.read_bytes()+b'changed')
            with self.assertRaisesRegex(ValueError,'源视频内容已变化'):highlight.export_timeline(items,target)

    def test_optional_ai_failure_keeps_local_candidates_and_reason(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'source.mp4';source.write_bytes(b'fixture')
            digest=highlight.fingerprint(source);cache=root/'cache';cache.mkdir()
            features=[dict(at=i*2+1,motion=i%4,audio=i%3,detail=30+i%2,light=100) for i in range(10)]
            from app.project_store import write_json
            write_json(cache/f'{digest}-signals-{highlight.SCHEMA}.json',dict(schema=highlight.SCHEMA,fingerprint=digest,features=features))
            logs=[]
            with patch.object(highlight,'probe',return_value=dict(duration=20,has_audio=True)),patch('app.ai_storyboard.routing.vision_client',side_effect=ValueError('fixture model not configured')):
                rows=highlight.analyze(source,cache,4,2,use_ai=True,log=lambda *x:logs.append(x[-1]))
            self.assertTrue(rows);self.assertTrue(all(r['scoreSource']=='local' for r in rows))
            self.assertTrue(any('fixture model not configured' in s for s in logs))

    def test_saved_project_round_trip_missing_source_and_invalid_update(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'源片.mp4';source.write_bytes(b'original')
            row=dict(source=str(source),fingerprint=highlight.fingerprint(source),sourceDuration=30,start=3,end=10,role='hook',score=88,api_key='MUST-NOT-SAVE')
            project=highlight.save_project(root/'剪辑.json',[row],[row],seconds=7,count=4,use_ai=True)
            before=project.read_bytes();self.assertNotIn('MUST-NOT-SAVE',before.decode())
            data=highlight.load_project(project)
            self.assertEqual(data['timeline'][0]['start'],3);self.assertEqual(data['settings']['count'],4);self.assertFalse(data['missing'])
            with self.assertRaises(ValueError):highlight.save_project(project,[row],[dict(row,end=100)])
            self.assertEqual(project.read_bytes(),before)
            source.unlink();data=highlight.load_project(project)
            self.assertEqual(len(data['timeline']),1);self.assertEqual(data['missing'],[str(source.resolve())])
            with self.assertRaisesRegex(ValueError,'源视频已移动'):highlight.export_timeline(data['timeline'],root/'output.mp4')

    def test_one_ai_candidate_failure_does_not_skip_later_candidates(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'source.mp4';source.write_bytes(b'fixture')
            digest=highlight.fingerprint(source);cache=root/'cache';cache.mkdir()
            features=[dict(at=i*2+1,motion=i%4,audio=i%3,detail=30+i%2,light=100) for i in range(10)]
            from app.project_store import write_json
            write_json(cache/f'{digest}-signals-{highlight.SCHEMA}.json',dict(schema=highlight.SCHEMA,fingerprint=digest,features=features))
            logs=[];client=object()
            with patch.object(highlight,'probe',return_value=dict(duration=20,has_audio=True)),patch('app.ai_storyboard.routing.vision_client',return_value=client),patch('app.ai_storyboard.routing.route_label',return_value='fixture model'),patch('app.ai_storyboard.retry.single_attempt',side_effect=lambda c:c),patch('app.storyboard.ffmpeg_tools.extract_frame'),patch('app.ai_storyboard.retry.run_model_task',side_effect=[ValueError('first candidate failed'),((90,'第二个候选已评分'),1)]) as task:
                rows=highlight.analyze(source,cache,4,2,use_ai=True,log=lambda *x:logs.append(x[-1]))
            self.assertEqual(task.call_count,2);self.assertEqual({r['scoreSource'] for r in rows},{'local','ai+local'})
            self.assertTrue(any('继续其他候选' in s for s in logs))

    def test_batch_exports_continue_and_retry_only_failed_steps(self):
        from unittest.mock import patch
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'source.mp4';source.write_bytes(b'fixture');folder=root/'exports'
            items=[dict(source=str(source),fingerprint=highlight.fingerprint(source),sourceDuration=20,start=i*3,end=i*3+2,role='body',score=80-i) for i in range(3)]
            calls=[];fail_video=[True];fail_cover=[True]
            def video(items,target,*args):
                calls.append(items[0]['start'])
                if items[0]['start']==3 and fail_video[0]:fail_video[0]=False;raise RuntimeError('fixture encoder failure')
                target.write_bytes(b'encoded video')
            def cover(source,target,at):
                if source.name.startswith('高光_01') and fail_cover[0]:fail_cover[0]=False;raise RuntimeError('fixture frame failure')
                Image.new('RGB',(64,96),'blue').save(target)
            logs=[]
            with patch.object(highlight,'export_timeline',side_effect=video),patch('app.storyboard.ffmpeg_tools.extract_frame',side_effect=cover):
                with self.assertRaisesRegex(RuntimeError,'2 个候选未完整导出'):
                    highlight.export_candidates(items,folder,log=lambda *x:logs.append(x[-1]))
                state=json.loads((folder/'高光导出清单.json').read_text())['items']
                self.assertEqual([r['status'] for r in state],['failed','failed','complete'])
                first=folder/state[0]['file'];first_mtime=first.stat().st_mtime_ns
                result=highlight.export_candidates(items,folder)
            self.assertTrue(all(r['status']=='complete' for r in result))
            self.assertEqual(first.stat().st_mtime_ns,first_mtime)
            self.assertEqual(calls,[0,3,6,3])
            self.assertEqual(len(highlight.export_history(folder)),3)
            self.assertTrue(any('fixture encoder failure' in text for text in logs))

"""Cross-feature contracts for the 1.2.0 delivery flow."""
import dataclasses
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image
from app import works,processing_schemes as schemes,report_templates as templates,task_center,batch_queue
from app.dedup.processor import VideoSettings,probe,validate_av_timeline
from app.delivery_repair import Journal

from app.media_tools import executable
try:
    TEST_FFMPEG=executable('ffmpeg');TEST_FFPROBE=executable('ffprobe')
except FileNotFoundError:
    TEST_FFMPEG=TEST_FFPROBE=None
from app.storyboard.models import TranscriptSegment

class CrossDeliveryTests(unittest.TestCase):
    def test_retimed_delivery_uses_final_files_and_preserves_episode_numbers_after_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/'source';src.mkdir()
            for n in range(1,4):(src/f'第{n}集.mp4').write_bytes(b'fixture')
            req=works.WorkRequest(src,root/'out','作品',generated_synopsis='简介',mode=works.MODE_NORMAL,
                video_settings=VideoSettings(smart_retime=True),deliver_report=False,deliver_storyboard=False,deliver_engineering=False)
            def process(source,out,*args,**kw):
                if source.name=='第2集.mp4':raise RuntimeError('fixture failure')
                path=out/kw['filename'];path.write_bytes(b'output');return path
            with patch.object(works,'executable',return_value='ffmpeg'),patch.object(works,'process_video',side_effect=process),patch.object(works,'_run_deliverables',return_value=(0,0)) as delivery:
                self.assertEqual(works.run_work(req,lambda *_:None),(2,1))
            self.assertEqual(delivery.call_args.kwargs['episode_numbers'],[1,3])
            self.assertEqual([p.name for p in delivery.call_args.args[1]],['作品 - 第1集.mp4','作品 - 第3集.mp4'])
            self.assertTrue(all(p.parent==root/'out/作品' for p in delivery.call_args.args[1]))

@unittest.skipUnless(TEST_FFMPEG and TEST_FFPROBE,'requires FFmpeg')
class CrossRealMediaTests(unittest.TestCase):
    def test_scheme_batch_template_full_merge_segments_and_resume(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/'中文 剧集';src.mkdir();out=root/'交付'
            ffmpeg=TEST_FFMPEG
            # 260 seconds forces two >=1-minute segments with the 2-minute rule.
            source=src/'第1集.mp4'
            subprocess.run([ffmpeg,'-v','error','-y','-f','lavfi','-i','testsrc2=s=160x96:r=25:d=65','-f','lavfi','-i','sine=frequency=400:sample_rate=48000:duration=65','-c:v','libx264','-preset','ultrafast','-c:a','aac','-shortest',str(source)],capture_output=True,check=True)
            for n in range(2,5):shutil.copyfile(source,src/f'第{n}集.mp4')
            background=root/'底稿.png';Image.new('RGB',(700,990),'white').save(background)
            library=templates.Store(root/'templates');key=library.import_file(background,'交叉测试模板')
            template=library.save(key,[templates.field('title',x=.1,y=.1,width=.8,height=.08),templates.field('episode_count',x=.2,y=.3,width=.2,height=.06)])
            settings=VideoSettings(merge_full_series=True,long_video_segment_minutes=2,long_video_min_tail_minutes=1,
                smart_retime=True,auto_quality=False,encoder_mode='cpu',encoder_preset='fast',sharpen=0)
            store=schemes.Store(root/'schemes.db');key=store.save(dict(schema=schemes.SCHEMA,name='整剧2分钟',mode=works.MODE_NORMAL,settings=dataclasses.asdict(settings),options={'merge_episodes':1}))
            packed=store.export_file(key,root/'参数.json');other=schemes.Store(root/'imported.db');loaded=other.get(other.import_file(packed))
            req=works.WorkRequest(src,out,'交叉验证',generated_synopsis='简介',mode=loaded['mode'],video_settings=VideoSettings(**loaded['settings']),
                deliver_cost=True,report_profile={'institution':'测试机构','cost_template':str(template)},deliver_report=False,deliver_storyboard=False,deliver_engineering=False)
            registry=task_center.Registry(root/'tasks.db');batch=batch_queue.enqueue([req],registry=registry)
            # Tail detection itself is covered separately; retain all fixture time here.
            with patch('app.video_merge.detect_repeated_tail',return_value=0),patch('app.storyboard.transcript.transcribe',return_value=[TranscriptSegment(0,260,'台词')]):
                ok,failed=batch_queue.run(batch,registry=registry)
                self.assertEqual((ok,failed),(1,0))
                task=batch_queue.get(batch,registry=registry)['tasks'][0]
                self.assertEqual(task['status'],'complete')
                journal=Journal(registry.get(task['id'])['journal']);parts=[Path(p) for p in journal.data['steps']['video:full-series-segments']['pieces']]
                self.assertEqual(len(parts),2)
                for path in parts:
                    metadata=probe(path);validate_av_timeline(metadata)
                    self.assertGreaterEqual(metadata['bit_rate'],4_000_000);self.assertGreaterEqual(metadata['duration'],60)
                costs=list((out/'交叉验证').glob('成本配置_*.png'));self.assertEqual(len(costs),1)
                hashes={str(p):templates.sha(p) for p in [*parts,*costs]}
                with patch.object(works,'process_video',side_effect=AssertionError('verified mother must be reused')):
                    task_center.execute(task['id'],registry=registry,kind='resume')
                self.assertEqual({str(p):templates.sha(p) for p in [*parts,*costs]},hashes)

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from app import rail_delivery as rail
from app.media_tools import executable
from app.process_utils import hidden_process_options


class RailTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.out=self.root/'中文作品';self.out.mkdir()
        self.video=self.root/'真实片段.mp4'
        subprocess.run([executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc2=s=320x180:r=1:d=31',
            '-f','lavfi','-i','sine=frequency=600:duration=31','-c:v','libx264','-c:a','aac','-shortest',str(self.video)],check=True,capture_output=True,**hidden_process_options())
        cache=self.out/'.delivery-cache';cache.mkdir()
        self.cache=cache/'analysis-0001.json'
        self.cache.write_text(json.dumps(dict(video_path=str(self.video),duration=31,scenes=[dict(index=1,start=0,end=31,frame_path=None)],
            transcript=[dict(start=.5,end=2,text='真实转写示例'),dict(start=30,end=31,text='末页对白')]),ensure_ascii=False),encoding='utf-8')

    def test_real_waveform_paginated_images_and_cached_resume(self):
        peaks=rail._wave(self.video,0,1,100,lambda:False)
        self.assertGreater(float(max(peaks)),.1)
        result=rail.export_rails(self.out,page_seconds=30)
        self.assertEqual((result['ok'],result['failed']),(1,0))
        data=json.loads(result['manifest'].read_text(encoding='utf-8'));item=data['episodes']['1']
        self.assertEqual(len(item['files']),2);self.assertEqual(item['transcript'][1]['text'],'末页对白')
        self.assertEqual(item['files'][1]['start'],30)
        for record in item['files']:
            path=result['manifest'].parent/record['path']
            with Image.open(path) as image:self.assertEqual(image.size,(2000,1100))
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),record['sha256'])
        with patch.object(rail,'_render_page',side_effect=AssertionError('must reuse')):
            self.assertEqual(rail.export_rails(self.out,page_seconds=30)['ok'],1)
        target=result['manifest'].parent/item['files'][1]['path'];target.write_bytes(b'corrupt')
        self.assertEqual(rail.export_rails(self.out,page_seconds=30)['ok'],1)

    def test_bad_episode_never_blocks_other_episodes(self):
        data=json.loads(self.cache.read_text(encoding='utf-8'));data['video_path']=str(self.root/'missing.mp4')
        (self.cache.parent/'analysis-0002.json').write_text(json.dumps(data),encoding='utf-8')
        result=rail.export_rails(self.out,page_seconds=30)
        self.assertEqual((result['ok'],result['failed']),(1,1))
        manifest=json.loads(result['manifest'].read_text(encoding='utf-8'))
        self.assertIn('源视频',manifest['episodes']['2']['error'])
        self.assertEqual(manifest['episodes']['1']['status'],'complete')

    def test_cancel_keeps_prior_manifest_and_outputs(self):
        result=rail.export_rails(self.out,page_seconds=30);before=result['manifest'].read_bytes()
        with self.assertRaises(rail.ProcessingCancelled):rail.export_rails(self.out,page_seconds=30,should_stop=lambda:True)
        self.assertEqual(result['manifest'].read_bytes(),before)
        self.assertFalse(list((self.out/'分轨长图').glob('.rail-*')))

    def test_missing_transcript_is_not_replaced_by_ai_dialogue(self):
        data=json.loads(self.cache.read_text(encoding='utf-8'));data['transcript']=[];self.cache.write_text(json.dumps(data),encoding='utf-8')
        result=rail.export_rails(self.out,page_seconds=30)
        record=json.loads(result['manifest'].read_text(encoding='utf-8'))['episodes']['1']
        self.assertEqual(record['transcript'],[])
        with self.assertRaises(ValueError):rail.export_rails(self.out,page_seconds=1)
        self.assertFalse(rail._valid_file(result['manifest'].parent,dict(path='../../secret',sha256='x')))

    def test_corrupt_episode_record_and_live_export_lock_are_isolated(self):
        (self.cache.parent/'analysis-0002.json').write_text('{broken',encoding='utf-8')
        result=rail.export_rails(self.out,page_seconds=30)
        self.assertEqual((result['ok'],result['failed']),(1,1))
        manifest=json.loads(result['manifest'].read_text(encoding='utf-8'))
        self.assertIn('缓存读取失败',manifest['episodes']['2']['error'])
        with rail._export_lock(self.out/'分轨长图'):
            with self.assertRaisesRegex(ValueError,'已有分轨'):rail.export_rails(self.out,page_seconds=30)
        self.assertFalse((self.out/'分轨长图/.export.lock').exists())

    def test_proof_selection_uses_only_current_verified_generation(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            out=Path(d);root=out/'分轨长图';(root/'new').mkdir(parents=True);(root/'old').mkdir()
            new=root/'new/page.png';new.write_bytes(b'new');(root/'old/page.png').write_bytes(b'old')
            data={'episodes':{'1':{'status':'complete','files':[{'path':'new/page.png','sha256':hashlib.sha256(b'new').hexdigest()}]}}}
            (root/'分轨清单.json').write_text(json.dumps(data),encoding='utf-8')
            from app.rail_delivery import current_delivery_files
            paths,issues=current_delivery_files(out)
            self.assertFalse(issues);self.assertIn(new.resolve(),[p.resolve() for p in paths]);self.assertNotIn(root/'old/page.png',paths)
            new.write_bytes(b'bad');paths,issues=current_delivery_files(out);self.assertTrue(issues);self.assertNotIn(new,paths)

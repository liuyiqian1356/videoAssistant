import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app import reorder
from app.highlight import fingerprint
from app.media_tools import executable
from app.process_utils import hidden_process_options


class ReorderTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.sources=[]
        for n,color in enumerate(('red','blue'),1):
            path=self.root/f'第{n}集.mp4'
            subprocess.run([executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i',f'color=c={color}:s=320x180:r=25:d=1',
                '-f','lavfi','-i',f'sine=frequency={n*500}:duration=1','-c:v','libx264','-c:a','aac','-shortest',str(path)],check=True,capture_output=True,**hidden_process_options())
            self.sources.append(dict(episode=n,path=str(path),fingerprint=fingerprint(path),duration=1,summary=f'第{n}集剧情依据',analysed=True))
        self.plan=dict(schema=1,title='测试',sources=self.sources,order=[1,2],dependencies=[],reasons={},origin='manual')

    def test_order_requires_every_episode_once_and_acyclic_satisfied_dependencies(self):
        for order in ([1],[1,1],[1,3],[True,2]):
            plan=dict(self.plan,order=order)
            with self.assertRaises(ValueError):reorder.validate(plan)
        for deps in ([dict(before=1,after=2),dict(before=2,after=1)],[dict(before=2,after=1)]):
            with self.assertRaises(ValueError):reorder.validate(dict(self.plan,dependencies=deps))
        path=self.root/'方案.json';reorder.save_plan(path,self.plan);self.assertEqual(reorder.load_plan(path),self.plan)

    def test_ai_retries_validation_and_never_mutates_original_plan(self):
        class Client:
            route_info={}
            def __init__(self):self.calls=0
            def complete(self,*_):
                self.calls+=1
                if self.calls==1:return '{"order":[1,1],"dependencies":[],"reasons":{}}'
                return '{"order":[2,1],"dependencies":[{"before":2,"after":1,"reason":"先交代起因"}],"reasons":{"2":"先交代起因","1":"再展示结果"}}'
        client=Client();candidate=reorder.suggest(self.plan,client=client,wait=lambda *_:True)
        self.assertEqual(client.calls,2);self.assertEqual(candidate['order'],[2,1]);self.assertEqual(self.plan['order'],[1,2])
        original=copy.deepcopy(self.plan);original['sources'][0]['analysed']=False
        with self.assertRaisesRegex(Exception,'重试 3 次'):reorder.suggest(original,client=Client(),wait=lambda *_:True)
        self.assertEqual(original['order'],[1,2])

    def test_real_export_keeps_order_audio_and_source_bytes_and_can_resume(self):
        import cv2
        target=self.root/'重排.mp4';plan=dict(self.plan,order=[2,1]);before=[Path(s['path']).read_bytes() for s in self.sources]
        with self.assertRaisesRegex(ValueError,'确认'):reorder.export(plan,target)
        reorder.export(plan,target,confirmed=True)
        info=reorder.probe(target);self.assertTrue(info['has_audio']);self.assertGreaterEqual(info['bit_rate'],4_000_000)
        cap=cv2.VideoCapture(str(target))
        try:
            cap.set(cv2.CAP_PROP_POS_MSEC,300);ok,frame=cap.read();self.assertTrue(ok);self.assertGreater(float(frame[:,:,0].mean()),200)
            cap.set(cv2.CAP_PROP_POS_MSEC,1300);ok,frame=cap.read();self.assertTrue(ok);self.assertGreater(float(frame[:,:,2].mean()),200)
        finally:cap.release()
        self.assertEqual([Path(s['path']).read_bytes() for s in self.sources],before)
        with patch('app.video_merge.merge_episode_group',side_effect=AssertionError('must reuse')):self.assertEqual(reorder.export(plan,target,confirmed=True),target.resolve())
        self.assertTrue(json.loads(target.with_suffix('.reorder.json').read_text(encoding='utf-8'))['humanConfirmed'])

    def test_source_change_and_render_failure_preserve_old_output(self):
        target=self.root/'旧成片.mp4';target.write_bytes(b'previous')
        with patch('app.video_merge.merge_episode_group',side_effect=RuntimeError('injected')):
            with self.assertRaisesRegex(RuntimeError,'injected'):reorder.export(self.plan,target,confirmed=True)
        self.assertEqual(target.read_bytes(),b'previous')
        Path(self.sources[0]['path']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'已变化'):reorder.export(self.plan,target,confirmed=True)
        self.assertEqual(target.read_bytes(),b'previous')

    def test_build_plan_detects_missing_episode_and_uses_current_deliveries(self):
        from app.delivery_repair import Journal
        from app.works import WorkRequest
        cache=self.root/'.delivery-cache';cache.mkdir()
        for n,path in ((1,self.sources[0]['path']),(3,self.sources[1]['path'])):
            (cache/f'analysis-{n:04d}.json').write_text(json.dumps(dict(video_path=path,duration=1,scenes=[],transcript=[dict(start=0,end=1,text='依据')])),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'缺少'):reorder.build_plan(self.root)
        journal=Journal(self.root/'.delivery-state.json',WorkRequest(self.root,self.root,'测试'))
        for n,item in enumerate(self.sources,1):journal.record(f'video:{n}','video','视频',number=n,target=item['path'])
        plan=reorder.build_plan(self.root)
        self.assertEqual(plan['order'],[1,2]);self.assertFalse(plan['sources'][1]['analysed'])

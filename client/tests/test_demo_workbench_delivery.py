import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import nullcontext
from urllib.parse import unquote
from app.demo_video import publish_workbench,build_tour,export_demo,export_workbench,prepare_episode
from app.dedup.processor import ProcessingCancelled

class DeliveryWorkbenchTests(unittest.TestCase):
    def test_exported_still_removes_ocr_region_and_keeps_text_material(self):
        from types import SimpleNamespace
        from PIL import Image, ImageDraw
        from app.demo_video import current_workbench_files

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            root = out / 'cache'
            data = self.fixture(root, 1)
            shot = data['episodes'][0]['shots'][0]
            shot.update(screenText=['画面字幕'], previewPath='preview.png', referencePaths=['preview.png'])
            source = root / 'preview.png'
            original = Image.new('RGB', (96, 64), '#193652')
            ImageDraw.Draw(original).rectangle((30, 42, 65, 49), fill='white')
            original.save(source)
            video = out / '第1集.mp4'
            video.touch()
            result = SimpleNamespace(txts=['画面字幕'], boxes=[[(30, 42), (65, 42), (65, 49), (30, 49)]], scores=[.99])
            with patch('rapidocr.RapidOCR', return_value=lambda _: result):
                publish_workbench(out, root, data, [video], lambda:False, lambda *_:None)
            manifest = json.loads((out/'工作台素材/project.json').read_text(encoding='utf-8'))
            published = manifest['episodes'][0]['shots'][0]
            self.assertEqual(published['screenText'], ['画面字幕'])
            cleaned = out / unquote(published['previewPath'])
            self.assertEqual(published['referencePaths'], [published['previewPath']])
            self.assertIn(cleaned, current_workbench_files(out))
            with Image.open(cleaned) as image:
                self.assertNotEqual(image.getpixel((45, 45)), original.getpixel((45, 45)))
                self.assertEqual(image.getpixel((0, 0)), original.getpixel((0, 0)))
            with Image.open(source) as image:
                self.assertEqual(image.tobytes(), original.tobytes())

    def fixture(self,root,n=4):
        root.mkdir(parents=True,exist_ok=True);(root/'preview.jpg').write_bytes(b'fixture picture')
        episodes=[dict(episode=i,sourcePath=f'第{i}集.mp4',sourceFile='/private/source',sourceFingerprint=f'hash{i}',layoutVersion=2,durationMs=2000,
            shots=[dict(index=1,startMs=0,endMs=2000,previewPath='preview.jpg',analysis=dict(prompt='测试 </script> 提示词',shot_summary='样例'),analysisStatus='complete',assetReferences=[])]) for i in range(1,n+1)]
        steps,duration=build_tour(episodes)
        return dict(title='中文测试',episodes=episodes,steps=steps,duration=duration,assets=[],scriptFiles=[])

    def test_portable_all_episodes_script_safe_and_no_cache_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/'交付';out.mkdir();root=out/'.delivery-cache/demo-project';data=self.fixture(root)
            external=Path(tmp)/'外部中文视频.mp4';external.write_bytes(b'fixture video');original=copy.deepcopy(data)
            page=publish_workbench(out,root,data,[external]*4,lambda:False,lambda *_:None)
            self.assertEqual(data,original);text=page.read_text(encoding='utf-8');self.assertIn('\\u003c/script>',text)
            public=json.loads((out/'工作台素材/project.json').read_text(encoding='utf-8'))
            self.assertEqual(len(public['episodes']),4);self.assertNotIn('sourceFile',public['episodes'][0]);self.assertNotIn('.delivery-cache',text)
            import shutil
            moved=Path(tmp)/'移动';shutil.copytree(out,moved)
            for e in public['episodes']:
                self.assertTrue((moved/unquote(e['videoPath'])).is_file());self.assertTrue((moved/unquote(e['shots'][0]['previewPath'])).is_file())

    def test_record_failure_retains_html_and_episode_failure_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);root=out/'.delivery-cache/demo-project';data=self.fixture(root)
            videos=[out/f'第{i}集.mp4' for i in range(1,5)]
            for video in videos:video.write_bytes(b'video')
            def prepare(out,root,number,*args,**kwargs):
                if number==2:raise ValueError('该集解码失败')
                return copy.deepcopy(data['episodes'][number-1])
            with patch('app.ai_storyboard.routing.vision_client',return_value=None),patch('app.demo_video.prepare_episode',side_effect=prepare),patch('app.browser_capture.record_page',side_effect=RuntimeError('录制失败')),patch('app.browser_capture.serve_directory',return_value=nullcontext('http://localhost')):
                with self.assertRaisesRegex(RuntimeError,'录制失败'):export_demo(out,'测试',videos,lambda:False,lambda *_:None,lambda *_:None)
            public=json.loads((out/'工作台素材/project.json').read_text(encoding='utf-8'))
            self.assertEqual(len(public['episodes']),4);self.assertIn('该集解码失败',public['episodes'][1]['error']);self.assertTrue(public['episodes'][3]['shots']);self.assertTrue((out/'制作工作台.html').is_file())

    def test_html_only_publishes_references_without_cutting_or_recording(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);root=out/'.delivery-cache/demo-project';data=self.fixture(root,1)
            video=out/'第1集.mp4';video.write_bytes(b'video');messages=[]
            def prepare(*args,**kwargs):
                self.assertFalse(kwargs['clips'])
                return copy.deepcopy(data['episodes'][0])
            with patch('app.ai_storyboard.routing.vision_client',return_value=None),patch('app.demo_video.prepare_episode',side_effect=prepare),patch('app.browser_capture.record_page',side_effect=AssertionError('HTML must not record')),patch('app.browser_capture.capture_png',side_effect=AssertionError('HTML must not capture')):
                page=export_workbench(out,'测试',[video],lambda:False,lambda c,m:messages.append(m),lambda *_:None)
            self.assertTrue(page.is_file());self.assertFalse((out/'工程演示视频.mp4').exists())
            self.assertNotIn('失败',messages[-1])
            public=json.loads((out/'工作台素材/project.json').read_text(encoding='utf-8'))
            self.assertEqual(public['assets'],[])
            self.assertTrue(any(s['kind']=='clip' for s in public['steps']))
            self.assertTrue((out/unquote(public['episodes'][0]['shots'][0]['previewPath'])).is_file())

    def test_engineering_reuse_avoids_ai_and_frame_extraction(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);root=out/'.delivery-cache/demo-project';root.mkdir(parents=True)
            engineering=out/'AI分镜工程图';data=self.fixture(engineering,1)
            video=out/'视频.mp4';video.write_bytes(b'fixture video');e=data['episodes'][0];e['sourceFingerprint']=hashlib.sha256(video.read_bytes()).hexdigest()
            (engineering/'episode-0001.json').write_text(json.dumps(e),encoding='utf-8')
            with patch('app.storyboard.pipeline.analyze_video',side_effect=AssertionError('不要重复分析')),patch('app.storyboard.workbench.export_episode',side_effect=AssertionError('不要重复抽帧')):
                result=prepare_episode(out,root,1,video,None,lambda *_:None,lambda:False,clips=False)
            self.assertEqual(result['shots'][0]['analysis']['prompt'],e['shots'][0]['analysis']['prompt']);self.assertTrue((root/result['shots'][0]['previewPath']).is_file())

    def test_cancel_never_publishes_partial_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);root=out/'cache';data=self.fixture(root,1)
            with self.assertRaises(ProcessingCancelled):publish_workbench(out,root,data,[out/'video.mp4'],lambda:True,lambda *_:None)
            self.assertFalse((out/'制作工作台.html').exists())

    def test_archive_uses_current_manifest_and_respects_full_video_exclusion(self):
        from app.demo_video import current_workbench_files
        from app.submission_package import inspect_materials
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);root=out/'cache';data=self.fixture(root,1)
            video=out/'第1集.mp4';video.write_bytes(b'video')
            publish_workbench(out,root,data,[video],lambda:False,lambda *_:None)
            (out/'工作台素材/stale.mp4').write_bytes(b'stale export')
            current=current_workbench_files(out,False)
            self.assertNotIn(video,current);self.assertNotIn(out/'工作台素材/stale.mp4',current)
            info=inspect_materials(out)
            self.assertEqual(next(row['category'] for row in info['files'] if row['path']=='第1集.mp4'),'成片')

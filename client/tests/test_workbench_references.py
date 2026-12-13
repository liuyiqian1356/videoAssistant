import hashlib,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import test_project_workbench as fixtures
from test_project_workbench import Vision
from app import asset_library,project_store
from app.demo_video import stage_assets
from app.project_preview import ShotPlayer,source_path

class ReferenceTests(unittest.TestCase):
    def test_engineering_http_page_can_load_sibling_assets(self):
        import re
        from urllib.request import urlopen
        from urllib.parse import urljoin
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);root,video,analysis,episode,frame=fixtures.ProjectTests().prepare(out)
            source=out/'参考.png';Image.new('RGB',(80,80),'blue').save(source)
            asset=asset_library.import_asset(out,source,'character','人物')
            project_store.save_asset_bindings(out,1,1,[asset['id']])
            loaded=[]
            def capture(url,png,*args,**kwargs):
                html=urlopen(url).read().decode('utf-8')
                for src in re.findall(r'<img[^>]+src="([^"]+)"',html):
                    with urlopen(urljoin(url,src)) as response:
                        self.assertEqual(response.status,200)
                        self.assertTrue(response.read())
                    loaded.append(src)
                Image.new('RGB',(80,80),'white').save(png)
                return True
            with patch('app.storyboard.workbench.extract_frame',side_effect=frame),patch('app.storyboard.workbench.capture_png',side_effect=capture):
                result=fixtures.export_episode(root,1,video,analysis,None,lambda *_:None,lambda:False)
            self.assertTrue(any('AI' in src and '%E8' in src for src in loaded),loaded)
            self.assertEqual(result['renderBackend'],'browser')

    def test_local_import_binding_reanalysis_and_prompt_preservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);root,video,analysis,episode,frame=fixtures.ProjectTests().prepare(out)
            source=out/'reference.png';Image.new('RGBA',(80,120),(0,120,200,150)).save(source)
            with patch('app.ai_storyboard.routing.image_client',side_effect=AssertionError('no API')):
                asset=asset_library.import_asset(out,source,'character','主人公','白衣黑发')
            self.assertEqual(asset['status'],'uploaded')
            with patch('app.ai_storyboard.routing.vision_client',return_value=Vision()):
                data=asset_library.identify_assets(out,force=True)
            self.assertIn(asset['id'],[a['id'] for a in data['assets']])
            project_store.save_asset_bindings(out,1,2,[asset['id']])
            project_store.save_prompt(out,1,2,'保留用户编辑')
            _,reopened=project_store.load_project(out)
            shot=reopened[0]['shots'][1]
            self.assertEqual(shot['analysis']['prompt'],'保留用户编辑')
            self.assertEqual(shot['assetIds'],[asset['id']])
            page=(root/'render/episode-0001/page.html').read_text()
            self.assertIn('主人公',page);self.assertIn('上传参考',page)
            from app.storyboard.workbench import export_episode
            with patch('app.storyboard.workbench.extract_frame',side_effect=frame):
                new=export_episode(root,1,video,analysis,None,lambda *_:None,lambda:False,render=False)
            self.assertEqual(new['shots'][1]['assetIds'],[asset['id']])
            self.assertEqual(new['shots'][1]['analysis']['prompt'],'保留用户编辑')
            project_store.save_asset_bindings(out,1,2,[])
            self.assertEqual(project_store.load_project(out)[1][0]['shots'][1]['assetIds'],[])

    def test_auto_binding_explicit_removal_and_invalid_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);fixtures.ProjectTests().prepare(out)
            with patch('app.ai_storyboard.routing.vision_client',return_value=Vision()):
                data=asset_library.identify_assets(out)
            self.assertEqual(project_store.load_project(out)[1][0]['shots'][0]['assetIds'],[data['assets'][0]['id']])
            project_store.save_asset_bindings(out,1,1,[])
            self.assertEqual(project_store.load_project(out)[1][0]['shots'][0]['assetIds'],[])
            with self.assertRaisesRegex(ValueError,'现有资产'):project_store.save_asset_bindings(out,1,1,['missing'])

    def test_demo_copies_uploaded_and_bound_images_and_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);fixtures.ProjectTests().prepare(out)
            source=out/'r.png';Image.new('RGB',(80,80),'blue').save(source)
            asset=asset_library.import_asset(out,source,'object','道具')
            project_store.save_asset_bindings(out,1,1,[asset['id']])
            _,episodes=project_store.load_project(out);root=out/'demo';root.mkdir()
            assets=stage_assets(out,root,episodes)
            self.assertEqual(assets[0]['status'],'uploaded')
            self.assertTrue((root/episodes[0]['shots'][0]['assetReferences'][0]['imagePath']).is_file())
            catalog=asset_library.read_catalog(out);catalog['assets'][0]['imagePath']='../outside.png'
            asset_library.save_catalog(out,catalog);_,episodes=project_store.load_project(out)
            self.assertEqual(stage_assets(out,root,episodes),[])
            self.assertEqual(episodes[0]['shots'][0]['assetReferences'][0]['status'],'missing')

    def test_bad_upload_and_reimport_preserves_generated_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);source=out/'bad.png';source.write_text('invalid')
            with self.assertRaises(Exception):asset_library.import_asset(out,source,'object','道具')
            Image.new('RGB',(10,10),'red').save(source)
            a=asset_library.import_asset(out,source,'object','道具')
            data=asset_library.read_catalog(out);data['assets'][0].update(status='complete',verification={'verified':True})
            asset_library.save_catalog(out,data)
            b=asset_library.import_asset(out,source,'object','道具')
            self.assertEqual(b['status'],'complete');self.assertEqual(a['id'],b['id'])
            self.assertEqual(len(asset_library.read_catalog(out)['assets']),1)

class PreviewTests(unittest.TestCase):
    def test_real_clip_interval_fingerprint_and_cancellation(self):
        import cv2,numpy as np
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'source.avi';writer=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'MJPG'),10,(64,48))
            for i in range(20):writer.write(np.full((48,64,3),i*10,dtype=np.uint8))
            writer.release();digest=hashlib.sha256(path.read_bytes()).hexdigest();player=ShotPlayer()
            self.assertEqual(source_path(Path(tmp),dict(episode=1,sourceFile=str(path))),path.resolve())
            player.play(path,digest,500,900);frames=[];done=None
            for _ in range(30):
                _,kind,value=player.frames.get(timeout=5)
                if kind=='frame':frames.append(np.asarray(value).mean())
                else:done=kind;break
            self.assertEqual(done,'done');self.assertTrue(frames)
            self.assertTrue(all(35<v<100 for v in frames),frames)
            player.play(path,'wrong',0,100)
            self.assertEqual(player.frames.get(timeout=5)[1],'error')
            player.play(path,digest,0,2000);player.stop();time.sleep(.1)
            self.assertTrue(player.frames.empty())

    def test_legacy_source_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);video=out/'renamed.mp4';video.touch()
            project_store.write_json(out/'.delivery-cache/analysis-0001.json',{'video_path':str(video)})
            self.assertEqual(source_path(out,{'episode':1,'sourcePath':'missing.mp4'}),video.resolve())

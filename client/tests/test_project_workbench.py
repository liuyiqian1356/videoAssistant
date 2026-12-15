import io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from app.storyboard.models import Scene,VideoAnalysis
from app.storyboard.workbench import scene_spans,export_episode
from app.project_store import write_json,save_prompt,load_project
from app import asset_library

class Vision:
    route_info={'provider':'test','model':'fixture-vision','source':'personal'}
    def describe(self,system,prompt,frames):
        if '返回 referenceId' in prompt:return json.dumps({'referenceId':'e1-s1'})
        if 'verified(bool)' in prompt:return json.dumps({'verified':True,'reason':'一致'})
        if 'referenceIds' in prompt:
            return json.dumps({'assets':[dict(kind='character',name='白衣女子',description='白衣黑发',referenceIds=['e1-s1'])]})
        return json.dumps(dict(prompt='模型提示词',shot_summary='实际镜头描述',character_asset='白衣女子'))

class ImageClient:
    supports_reference_image=True
    route_info={'provider':'test','model':'fixture-image','source':'personal'}
    def generate(self,prompt,reference_image=None):
        assert reference_image.is_file()
        buffer=io.BytesIO();Image.new('RGB',(100,120),'#667799').save(buffer,format='PNG')
        return buffer.getvalue()

class ProjectTests(unittest.TestCase):
    def prepare(self,out):
        video=out/'source.mp4';video.write_bytes(b'fixture')
        analysis=VideoAnalysis(video,6,[Scene(0,0,2),Scene(1,2,4),Scene(2,4,6)],[])
        root=out/'AI分镜工程图'
        def frame(video,path,at):Image.new('RGB',(100,80),'#8899aa').save(path)
        with patch('app.storyboard.workbench.extract_frame',side_effect=frame):
            episode=export_episode(root,1,video,analysis,Vision(),lambda *_:None,lambda:False,render=False)
        write_json(root/'episode-0001.json',episode)
        return root,video,analysis,episode,frame

    def test_actual_scenes_cover_full_video_without_gaps(self):
        analysis=VideoAnalysis(Path('v'),6,[Scene(0,0,2),Scene(1,2,4),Scene(2,4,6)],[])
        self.assertEqual(scene_spans(analysis),[(0,2),(2,4),(4,6)])
        with tempfile.TemporaryDirectory() as tmp:
            _,_,_,episode,_=self.prepare(Path(tmp))
            self.assertEqual([(s['startMs'],s['endMs']) for s in episode['shots']],[(0,2000),(2000,4000),(4000,6000)])

    def test_user_prompt_survives_reanalysis_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);root,video,analysis,episode,frame=self.prepare(out)
            save_prompt(out,1,2,'用户修订的提示词')
            _,reopened=load_project(out)
            self.assertEqual(reopened[0]['shots'][1]['analysis']['prompt'],'用户修订的提示词')
            with patch('app.storyboard.workbench.extract_frame',side_effect=frame):
                regenerated=export_episode(root,1,video,analysis,Vision(),lambda *_:None,lambda:False,render=False)
            self.assertEqual(regenerated['shots'][1]['analysis']['prompt'],'用户修订的提示词')
            self.assertTrue(regenerated['shots'][1]['promptEdited'])
            self.assertFalse(regenerated['shots'][0].get('promptEdited',False))

    def test_dense_cuts_merge_without_leaving_a_short_tail(self):
        analysis = VideoAnalysis(Path('v'), 5.5, [Scene(i, i/2, (i+1)/2) for i in range(11)], [])
        self.assertEqual(scene_spans(analysis), [(0, 2), (2, 5.5)])
        self.assertEqual(scene_spans(VideoAnalysis(Path('v'), 1.2, [], [])), [(0, 1.2)])

    def test_asset_reference_generation_verified_and_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);self.prepare(out)
            with patch('app.ai_storyboard.routing.vision_client',return_value=Vision()),patch('app.ai_storyboard.routing.image_client',return_value=ImageClient()):
                catalog=asset_library.identify_assets(out)
                asset=asset_library.generate_asset(out,catalog['assets'][0]['id'])
                self.assertEqual(asset['status'],'complete')
                self.assertTrue((out/asset['imagePath']).is_file())
                with patch('app.ai_storyboard.routing.image_client',side_effect=AssertionError('must reuse')):
                    asset_library.generate_asset(out,asset['id'])

    def test_rejected_identity_is_failed_not_published(self):
        class Reject(Vision):
            def describe(self,*args):
                if '返回 referenceId' in args[1]:return json.dumps({'referenceId':'e1-s1'})
                return '{"verified":false,"reason":"不是同一角色"}' 
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);self.prepare(out)
            with patch('app.ai_storyboard.routing.vision_client',return_value=Vision()):
                catalog=asset_library.identify_assets(out)
            with patch('app.ai_storyboard.routing.vision_client',return_value=Reject()),patch('app.ai_storyboard.routing.image_client',return_value=ImageClient()),patch('app.ai_storyboard.retry._wait_retry',return_value=True):
                with self.assertRaisesRegex(Exception,'不是同一角色'):
                    asset_library.generate_asset(out,catalog['assets'][0]['id'])
            saved=asset_library.read_catalog(out)['assets'][0]
            self.assertEqual(saved['status'],'failed')
            self.assertNotIn('imagePath',saved)
            self.assertEqual(list((out/'AI资产库').glob('*.png')),[])

    def test_same_cross_episode_asset_merges_duplicate_name(self):
        class Duplicate(Vision):
            def describe(self,*args):return json.dumps({'assets':[dict(kind='character',name='白衣女子',description='同一角色',referenceIds=['e1-s1'])]*2})
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);self.prepare(out)
            with patch('app.ai_storyboard.routing.vision_client',return_value=Duplicate()):
                self.assertEqual(len(asset_library.identify_assets(out)['assets']),1)

    def test_asset_image_repair_does_not_rerun_main_video(self):
        from app.works import WorkRequest
        from app.delivery_repair import Journal,repair_pending
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            req=WorkRequest(out,out,'项目',generated_synopsis='已有简介')
            journal=Journal(out/'.delivery-state.json',req)
            journal.record('asset:a','asset-image','角色设定图',asset_id='a',error='图片超时')
            with patch('app.asset_library.generate_asset') as generate,patch('app.works.process_video',side_effect=AssertionError('not main video')):
                self.assertEqual(repair_pending(journal.path,lambda *_:None),0)
                self.assertEqual(generate.call_args.args[1],'a')

    def test_reference_limit_matches_builtin_relay(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);root,_,_,episode,_=self.prepare(out)
            episode['shots']=episode['shots']*10
            for i,shot in enumerate(episode['shots']):
                episode['shots'][i]=dict(shot,index=i+1)
            write_json(root/'episode-0001.json',episode)
            refs,_=asset_library._evidence(out)
            self.assertEqual(len(refs),8)

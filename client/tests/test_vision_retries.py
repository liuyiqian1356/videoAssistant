import json
import tempfile
import unittest
import io
import urllib.error
from pathlib import Path
from unittest.mock import patch, Mock
from PIL import Image
from app.ai_storyboard.providers import ChatClient, ProviderError
from app.storyboard.vision_analysis import analyze_shot, VisionAnalysisFailed
from app.storyboard import workbench
from app.storyboard.models import VideoAnalysis, Scene
from app.delivery_repair import Journal, record_episode, save_analysis, repair_pending
from app.works import WorkRequest

VALID=json.dumps({'shot_summary':'厨娘在厨房备菜','prompt':'中景，人物移动'},ensure_ascii=False)
class SequenceClient:
    def __init__(self,values):self.values=iter(values);self.calls=0
    def describe(self,*args):
        self.calls+=1;value=next(self.values)
        if isinstance(value,Exception):raise value
        return value

class VisionRetryTests(unittest.TestCase):
    @patch('app.storyboard.vision_analysis._wait_retry',return_value=True)
    def test_invalid_json_retries_then_succeeds(self,wait):
        client=SequenceClient(['{"shot_summary":"字幕显示"哎呦""}',VALID]);logs=[]
        result,attempts=analyze_shot(client,'prompt',[],lambda *x:logs.append(x),lambda:False,'镜头1')
        self.assertEqual(attempts,2);self.assertEqual(client.calls,2)
        self.assertIn('厨娘',result['shot_summary'])
        self.assertTrue(any('重试 1/1' in x[1] for x in logs));self.assertFalse(any('原始内容' in x[1] for x in logs))

    @patch('app.storyboard.vision_analysis._wait_retry',return_value=True)
    def test_one_retry_bounds_visual_task_wait(self,wait):
        client=SequenceClient([ProviderError('timeout')]*4)
        with self.assertRaises(VisionAnalysisFailed) as caught:analyze_shot(client,'prompt',[],lambda *_:None,lambda:False,'镜头1')
        self.assertEqual(client.calls,2);self.assertEqual(caught.exception.attempts,2);self.assertEqual(wait.call_count,1)

    @patch('app.storyboard.vision_analysis._wait_retry',return_value=False)
    def test_cancel_during_backoff(self,wait):
        client=SequenceClient([ProviderError('timeout')])
        self.assertIsNone(analyze_shot(client,'prompt',[],lambda *_:None,lambda:False,'镜头1'));self.assertEqual(client.calls,1)

    @patch('app.storyboard.vision_analysis._wait_retry',return_value=True)
    def test_no_nested_transport_retries(self,wait):
        with tempfile.TemporaryDirectory() as folder:
            frame=Path(folder)/'frame.jpg';Image.new('RGB',(8,8)).save(frame)
            client=ChatClient('https://example.com','private-key','vision',attempts=3);opener=Mock()
            def fail(*args,**kwargs):raise urllib.error.HTTPError('https://example.com',429,'busy',{},io.BytesIO(b'{}'))
            opener.open.side_effect=fail
            with patch('app.ai_storyboard.providers.urllib.request.build_opener',return_value=opener),patch('app.ai_storyboard.providers.time.sleep',side_effect=AssertionError('nested retry')):
                with self.assertRaises(VisionAnalysisFailed):analyze_shot(client,'prompt',[frame],lambda *_:None,lambda:False,'镜头1')
            self.assertEqual(opener.open.call_count,2);self.assertEqual(client.attempts,3)

    @patch('app.storyboard.vision_analysis._wait_retry',return_value=True)
    def test_failed_shot_is_journaled_and_only_it_is_repaired(self,wait):
        class Client:
            route_info={'source':'personal','provider':'volcengine','model':'test-vision','host':'ark.cn-beijing.volces.com'}
            repaired=False
            def __init__(self):self.counts={1:0,2:0}
            def describe(self,system,prompt,frames):
                n=1 if prompt.startswith('镜头 1，') else 2;self.counts[n]+=1
                if n==2 and not self.repaired:raise ProviderError('timeout')
                return VALID
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);source=base/'input';source.mkdir();video=source/'1.mp4';video.write_bytes(b'video')
            out=base/'output'/'新作品';out.mkdir(parents=True)
            journal=Journal(out/'.delivery-state.json',WorkRequest(source,out.parent,'新作品',generated_synopsis='简介'))
            analysis=VideoAnalysis(video,3,[Scene(0,0,1.5),Scene(1,1.5,3)],[]);client=Client()
            def frame(_video,target,_at):Image.new('RGB',(32,18)).save(target)
            def capture(_url,target,*args,**kwargs):Image.new('RGB',(32,18)).save(target);return True
            with patch.object(workbench,'extract_frame',side_effect=frame),patch.object(workbench,'capture_png',side_effect=capture):
                episode=workbench.export_episode(out/'AI分镜工程图',1,video,analysis,client,lambda *_:None,lambda:False)
                record_episode(journal,1,video,episode)
                self.assertEqual(client.counts,{1:1,2:2})
                self.assertEqual(episode["shots"][1]["analysisRoute"]["source"],"personal")
                self.assertEqual(journal.failures[0][1]['failed_shots'][0]['index'],2)
                self.assertEqual(journal.failures[0][1]['failed_shots'][0]['attempts'],2)
                save_analysis(analysis,out/'.delivery-cache/analysis-0001.json');client.repaired=True
                with patch('app.ai_storyboard.routing.vision_client',return_value=client):self.assertEqual(repair_pending(journal.path,lambda *_:None),0)
                self.assertEqual(client.counts,{1:1,2:3})
                self.assertEqual(Journal(journal.path).data['steps']['engineering:1']['failed_shots'],[])

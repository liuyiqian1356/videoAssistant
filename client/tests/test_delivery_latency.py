import json,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from app.ai_storyboard.providers import ProviderError,model_choices
from app.ai_storyboard import model_catalog
from app.storyboard.vision_analysis import analyze_shot,VisionAnalysisFailed
from app.storyboard import workbench
from app.storyboard.models import VideoAnalysis,Scene

class LatencyTests(unittest.TestCase):
    def test_account_list_replaces_stale_choices_and_hides_retiring_models(self):
        rows=[dict(id='old',status='Retiring'),dict(id='new',status='Published',modalities=dict(input_modalities=['text','image'],output_modalities=['text'])),dict(id='disabled',enabled=False)]
        selected=model_choices(rows,'vision');self.assertEqual(selected,['new'])
        choices=model_catalog.merge_choices('volcengine','vision',selected,'old',authoritative=True)
        self.assertEqual(choices,['new'])
        self.assertNotIn('doubao-seed-2-0-pro-260215',model_catalog.merge_choices('volcengine','vision',[],'doubao-seed-2-0-pro-260215'))
        self.assertEqual(model_catalog.merge_choices('volcengine','vision',[],'old',authoritative=True),[])

    def test_permanent_permission_error_is_not_retried(self):
        class Client:
            calls=0
            def describe(self,*a):self.calls+=1;raise ProviderError('模型未开通',retryable=False,status=403)
        client=Client()
        with patch('app.storyboard.vision_analysis._wait_retry',side_effect=AssertionError('不能重试权限错误')):
            with self.assertRaises(VisionAnalysisFailed) as error:analyze_shot(client,'',[],lambda *_:None,lambda:False,'测试')
        self.assertEqual(client.calls,1)

    def run_episode(self,folder,client,stop):
        video=folder/'video.mp4';video.write_bytes(b'fixture')
        analysis=VideoAnalysis(video,24,[Scene(i,i*2,(i+1)*2) for i in range(12)],[])
        def frame(_video,target,_at):Image.new('RGB',(16,24),'blue').save(target)
        with patch.object(workbench,'extract_frame',side_effect=frame),patch.object(workbench.ai_config,'settings',return_value={'vision_concurrency':1}),patch('app.storyboard.vision_analysis._wait_retry',return_value=True):
            return workbench.export_episode(folder/'project',1,video,analysis,client,lambda *_:None,stop,render=False)

    def test_outage_circuit_skips_queued_shots_instead_of_waiting_for_every_one(self):
        class Client:
            calls=0
            def describe(self,*a):self.calls+=1;raise ProviderError('连接超时')
        with tempfile.TemporaryDirectory() as d:
            client=Client();episode=self.run_episode(Path(d),client,lambda:False)
            self.assertEqual(client.calls,6)
            self.assertEqual(len(episode['shots']),12)
            self.assertTrue(all(s['analysisStatus']=='failed' for s in episode['shots']))
            self.assertTrue(all(s['analysisAttempts']==0 for s in episode['shots'][3:]))

    def test_completed_shots_are_checkpointed_before_cancel(self):
        stop=threading.Event()
        class Client:
            calls=0
            def describe(self,*a):
                self.calls+=1
                if self.calls==2:stop.set()
                return json.dumps(dict(shot_summary='已完成',prompt='提示词'))
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);self.assertIsNone(self.run_episode(folder,Client(),stop.is_set))
            cached=json.loads((folder/'project/episode-0001.json').read_text(encoding='utf-8'))
            self.assertEqual(cached['shots'][0]['analysisStatus'],'complete')
            self.assertEqual(cached['shots'][0]['analysis']['prompt'],'提示词')

    def test_slow_drip_response_obeys_total_deadline(self):
        import time
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        from app.ai_storyboard.providers import ChatClient
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_POST(self):
                data=b'{"choices":[{"message":{"content":"OK"}}]}'
                self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers()
                try:
                    for byte in data:self.wfile.write(bytes([byte]));self.wfile.flush();time.sleep(.05)
                except (BrokenPipeError,ConnectionResetError):pass
        class Server(ThreadingHTTPServer):daemon_threads=True
        server=Server(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            client=ChatClient(f'http://127.0.0.1:{server.server_port}','fixture','fixture',timeout=.15)
            began=time.monotonic()
            with self.assertRaises(ProviderError):client.complete('','')
            self.assertLess(time.monotonic()-began,1,'响应不断发送少量字节也不能无限延长请求')
        finally:server.shutdown();server.server_close()

    def test_minimax_current_image_models_use_current_routes(self):
        from unittest.mock import patch
        from app.ai_storyboard.providers import MiniMaxImageClient
        client=MiniMaxImageClient('fixture','MiniMax-H3-Image',base_url='https://api.minimax.cn/v1')
        with patch.object(client.client,'_post',return_value={'data':[{'b64_json':'aW1hZ2U='}]}) as send:
            self.assertEqual(client.generate('测试'),b'image')
        self.assertEqual(send.call_args.args[0],'/images/generations');self.assertTrue(client.supports_reference_image)
        with tempfile.TemporaryDirectory() as tmp:
            frame=Path(tmp)/'reference.png';Image.new('RGB',(16,16)).save(frame)
            with patch.object(client.client,'_post',return_value={'data':[{'b64_json':'aW1hZ2U='}]}) as send:
                self.assertEqual(client.generate('测试',reference_image=frame),b'image')
            self.assertEqual(send.call_args.args[0],'/images/edits')
            self.assertTrue(send.call_args.args[1]['images'][0]['image_url'].startswith('data:image/jpeg;base64,'))

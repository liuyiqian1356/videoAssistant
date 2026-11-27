import tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from app import works
from app.storyboard import workbench
from app.storyboard.models import VideoAnalysis
from app.delivery_repair import Journal

class IsolationTests(unittest.TestCase):
    def test_waiting_poster_and_failed_script_do_not_block_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);video=out/'v.mp4';video.write_bytes(b'fixture')
            req=works.WorkRequest(out,out,'作品',mode=works.MODE_SCENES_OCR,deliver_engineering=False,
                 deliver_report=True,deliver_poster=True,deliver_storyboard=True,deliver_clips=False)
            entered=threading.Event();analysis_started=threading.Event();release=threading.Event();errors=[];logs=[]
            def poster(*args,**kw):
                entered.set();release.wait(3);raise RuntimeError('poster timeout fixture')
            def analyze(*args,**kw):analysis_started.set();return VideoAnalysis(video,3,[],[])
            def run():
                try:works._run_deliverables(req,[video],out,lambda *args:logs.append(args[-1]),lambda:False)
                except Exception as error:errors.append(error)
            with patch.object(works.package_assets,'export_metadata',return_value=('简介','1')),patch.object(works.package_assets,'export_poster',side_effect=poster),patch.object(works,'analyze_video',side_effect=analyze),patch.object(works,'export_analysis_docx',return_value=out/'report.docx'),patch.object(works,'_deliver_ai_storyboard',side_effect=ValueError('script invalid fixture')):
                thread=threading.Thread(target=run);thread.start()
                try:
                    self.assertTrue(entered.wait(2));self.assertTrue(analysis_started.wait(2))
                finally:release.set();thread.join(5)
            self.assertFalse(thread.is_alive());self.assertEqual(errors,[])
            self.assertTrue(any('script invalid fixture' in s for s in logs))
            failures=Journal(out/'.delivery-state.json').failures
            self.assertEqual({key for key,_ in failures},{'poster','storyboard'})

    def test_failed_browser_not_retried_for_each_episode_and_full_text_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);root=out/'AI分镜工程图';video=out/'v.mp4';video.write_bytes(b'fixture')
            analysis=VideoAnalysis(video,3,[],[])
            def frame(_video,path,_at):Image.new('RGB',(32,18)).save(path)
            def fallback(ep,root,target,stop):Image.new('RGB',(1472,1050)).save(target);return True
            from contextlib import contextmanager
            @contextmanager
            def serve(*args):yield 'http://localhost'
            workbench._BROWSER_FAILURES.pop(str(root.resolve()),None)
            with patch.object(workbench,'extract_frame',side_effect=frame),patch.object(workbench,'serve_directory',side_effect=serve),patch.object(workbench,'capture_png',side_effect=TimeoutError('screenshot 12 sec')),patch('app.storyboard.workbench_render.render_episode_png',side_effect=fallback):
                a=workbench.export_episode(root,1,video,analysis,None,lambda *_:None,lambda:False)
                b=workbench.export_episode(root,2,video,analysis,None,lambda *_:None,lambda:False)
                self.assertEqual(workbench.capture_png.call_count,1)
                self.assertEqual(a['renderBackend'],'local');self.assertEqual(b['renderBackend'],'local')

    def test_png_shortens_only_print_copy_and_never_user_prompt(self):
        from app.project_store import write_json,save_prompt
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);root=out/'AI分镜工程图';video=out/'v.mp4';video.write_bytes(b'fixture')
            analysis=VideoAnalysis(video,3,[],[])
            def frame(_video,path,_at):Image.new('RGB',(32,18)).save(path)
            with patch.object(workbench,'extract_frame',side_effect=frame):
                ep=workbench.export_episode(root,1,video,analysis,None,lambda *_:None,lambda:False,render=False)
            write_json(root/'episode-0001.json',ep)
            long_text='完整人工提示词'*300
            save_prompt(out,1,1,long_text)
            observed=[]
            def fallback(ep,root,target,stop):
                observed.append(ep['shots'][0]['analysis']['prompt'])
                Image.new('RGB',(1472,1050)).save(target);return True
            workbench._BROWSER_FAILURES[str(root.resolve())]='fixture unavailable'
            with patch('app.storyboard.workbench_render.render_episode_png',side_effect=fallback):
                result=workbench.export_episode(root,1,video,analysis,None,lambda *_:None,lambda:False)
            self.assertLess(len(observed[0]),300)
            self.assertEqual(result['shots'][0]['analysis']['prompt'],long_text)
            self.assertIn(long_text,(root/'render/episode-0001/page.html').read_text())

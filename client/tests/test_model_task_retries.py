import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from PIL import Image, ImageChops, ImageOps
from app.ai_storyboard.retry import generate_image, ModelTaskFailed, run_model_task, ModelTaskCancelled
from app.ai_storyboard.generator import generate_storyboard
from app.ai_storyboard import work_title
from app.storyboard import poster
from app import works
from app.delivery_repair import Journal, pending_count, repair_pending

class ModelTaskRetryTests(unittest.TestCase):
    @patch('app.ai_storyboard.retry._wait_retry', return_value=True)
    def test_script_json_and_semantic_failures_share_one_budget(self, wait):
        client=Mock()
        client.complete.side_effect=['bad json', '{"scenes":[]}', '{"scenes":[{"visual_prompt":12}]}',
            '{"title":"新剧名","scenes":[{"narration":"旁白","visual_prompt":"厨房中景"}]}']
        board=generate_storyboard(client,'厨娘')
        self.assertEqual(len(board.scenes),1);self.assertEqual(client.complete.call_count,4)
        self.assertEqual(wait.call_count,3)

    @patch('app.ai_storyboard.retry._wait_retry', return_value=True)
    def test_image_content_checked_before_retry_success(self, wait):
        stream=io.BytesIO();Image.new('RGB',(8,8)).save(stream,format='PNG');valid=stream.getvalue()
        client=Mock();client.generate.side_effect=[b'html error',OSError('timeout'),valid]
        self.assertEqual(generate_image(client,'poster'),valid);self.assertEqual(client.generate.call_count,3)

    @patch('app.ai_storyboard.retry._wait_retry', return_value=True)
    def test_image_exhaustion_is_exactly_four_attempts(self, wait):
        client=Mock();client.generate.return_value=b'invalid image'
        with self.assertRaises(ModelTaskFailed) as error:generate_image(client,'poster')
        self.assertEqual(error.exception.attempts,4);self.assertEqual(client.generate.call_count,4)

    @patch('app.ai_storyboard.retry._wait_retry', return_value=True)
    def test_identity_validation_is_retried(self, wait):
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary);(folder/'简介.txt').write_text('厨娘穿越古代以厨艺谋生')
            client=Mock();client.complete.side_effect=['{"title":"原始剧名","synopsis":"简介"}',
                '{"title":"御膳小娘子","synopsis":"厨娘以厨艺谋生"}']
            with patch.object(work_title,'chat_client',return_value=client):
                title,_=work_title.generate_work_identity(folder,'原始剧名',[folder/'1.mp4'],lambda:False,lambda *_:None)
            self.assertEqual(title,'御膳小娘子');self.assertEqual(client.complete.call_count,2)

    def test_cancel_during_backoff_does_not_make_more_requests(self):
        action=Mock(side_effect=OSError('timeout'))
        with self.assertRaises(ModelTaskCancelled):run_model_task(action,wait=lambda *_:False)
        self.assertEqual(action.call_count,1)

    def test_identity_repair_transitions_to_downstream_journal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'input';source.mkdir();(source/'1.mp4').touch()
            req=works.WorkRequest(source,root/'out','原始剧名',mode=works.MODE_NORMAL)
            old=works.identity_journal_path(req);Journal(old,req).record('identity','identity','命名',error='timeout')
            def resumed(request,log,stop,**kwargs):
                target=root/'out'/'新作品' / '.delivery-state.json'
                j=Journal(target,request);j.record('poster','poster','海报',error='timeout')
                previous=Journal(old);previous.data['redirect']=str(target.resolve());previous.save()
            with patch.object(works,'run_work',side_effect=resumed):self.assertEqual(repair_pending(old,lambda *_:None),1)
            current=Journal(old);self.assertNotEqual(current.path,old)
            self.assertEqual(pending_count([old,current.path]),1)
            with patch('app.storyboard.package_assets.export_poster') as generate:
                self.assertEqual(repair_pending(old,lambda *_:None),0)
                self.assertEqual(generate.call_count,1)

class PosterAvoidanceTests(unittest.TestCase):
    def test_all_title_pixels_including_shadow_stay_outside_subject(self):
        art=Image.new('RGB',poster.SIZE,'#35787c')
        protected=[(150,40,750,1180)]
        with patch.object(poster,'subject_regions',return_value=protected):
            output=poster.compose_poster(art,'小厨娘一锅封神')
        self.assertIsNone(ImageChops.difference(art.crop(protected[0]),output.crop(protected[0])).getbbox())
        self.assertIsNotNone(ImageChops.difference(art,output).getbbox())

    def test_full_subject_frame_refuses_to_overlay_text(self):
        with self.assertRaises(ValueError):poster.title_layout(Image.new('RGB',poster.SIZE),'厨娘封神',[(0,0,900,1200)])

class PosterRepairRetryTests(unittest.TestCase):
    @patch('app.ai_storyboard.retry._wait_retry', return_value=True)
    def test_poster_journal_records_only_exhausted_image_task(self, wait):
        from app.storyboard import package_assets
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'input';source.mkdir();video=source/'1.mp4';video.touch()
            out=root/'out';out.mkdir();client=Mock();client.generate.side_effect=OSError('timeout')
            journal=Journal(out/'.delivery-state.json',works.WorkRequest(source,out,'新作品'))
            with patch('app.ai_storyboard.routing.image_client',return_value=client), \
                 patch.object(package_assets,'select_theme_frame',return_value=Image.new('RGB',poster.SIZE,'#75887c')), \
                 patch.object(package_assets,'compose_poster',return_value=Image.new('RGB',poster.SIZE,'gold')):
                with self.assertRaises(RuntimeError):
                    journal.call('poster','poster','海报',lambda: package_assets.export_poster(
                        source,out,'新作品','厨娘穿越',video,lambda *_:None,lambda:False,require_ai=True))
            self.assertEqual(client.generate.call_count,4)
            self.assertEqual(len(journal.failures),1)
            self.assertIn('已重试 3 次',journal.failures[0][1]['error'])
            self.assertTrue((out/'海报.jpg').is_file())

    def test_successful_artwork_reused_after_layout_failure(self):
        from app.storyboard import package_assets
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'input';source.mkdir();video=source/'1.mp4';video.touch()
            out=root/'out';out.mkdir();stream=io.BytesIO();Image.new('RGB',(50,70)).save(stream,format='PNG')
            client=Mock();client.generate.return_value=stream.getvalue()
            with patch('app.ai_storyboard.routing.image_client',return_value=client), \
                 patch.object(package_assets,'select_theme_frame',return_value=Image.new('RGB',poster.SIZE)), \
                 patch.object(package_assets,'compose_poster',side_effect=ValueError('no layout')):
                with self.assertRaises(ValueError):package_assets.export_poster(source,out,'新作品','厨娘穿越',video,lambda *_:None,lambda:False,require_ai=True)
            with patch('app.ai_storyboard.routing.image_client',side_effect=AssertionError('must reuse completed image')), \
                 patch.object(package_assets,'compose_poster',return_value=Image.new('RGB',poster.SIZE)):
                package_assets.export_poster(source,out,'新作品','厨娘穿越',video,lambda *_:None,lambda:False,require_ai=True,force=True)
            self.assertEqual(client.generate.call_count,1)

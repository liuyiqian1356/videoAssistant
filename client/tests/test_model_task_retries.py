import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from PIL import Image, ImageChops, ImageDraw, ImageOps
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

    def test_retry_and_final_error_show_actual_model(self):
        client=Mock()
        client.route_info={'source':'personal','provider':'volcengine',
                           'model':'doubao-vision-123','host':'ark.example.com'}
        logs=[]
        with self.assertRaises(ModelTaskFailed) as caught:
            run_model_task(Mock(side_effect=OSError('403 overdue')), label='海报主题帧视觉筛选',
                           log=lambda _channel, message: logs.append(message),
                           wait=lambda *_: True, model_client=client)
        self.assertEqual(len(logs),3)
        self.assertTrue(all('调用模型：个人 Key · 火山方舟 · doubao-vision-123' in item for item in logs))
        self.assertIn('调用模型：个人 Key · 火山方舟 · doubao-vision-123', str(caught.exception))

    def test_first_attempt_model_success_is_logged(self):
        client=Mock()
        client.route_info={'source':'builtin','provider':'minimax',
                           'model':'MiniMax-M3.1-Flash','host':'license.example.com'}
        logs=[]
        self.assertEqual(run_model_task(lambda:'ok', label='海报主题帧视觉筛选',
                         log=lambda _channel, message: logs.append(message), model_client=client)[0], 'ok')
        self.assertEqual(len(logs), 1)
        self.assertIn('模型调用成功；调用模型：后台内置 · MiniMax · MiniMax-M3.1-Flash', logs[0])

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
    def test_video_frame_subtitle_is_cleaned_before_new_title(self):
        art=Image.new('RGB',poster.SIZE,'#35787c')
        ImageDraw.Draw(art).rectangle((100,780,300,830),fill='white')
        subtitle=[('旧字幕',(100,780,300,830))]
        with patch.object(poster,'_embedded_text',side_effect=[subtitle,subtitle,[]]):
            output=poster.compose_poster(art,'新剧名')
        self.assertNotEqual(output.getpixel((120,800)),(255,255,255))
        self.assertEqual(output.getpixel((120,300)),art.getpixel((120,300)))

    def test_source_cover_with_large_headline_is_rejected_for_regeneration(self):
        art=Image.new('RGB',poster.SIZE,'#35787c')
        ImageDraw.Draw(art).rectangle((80,730,820,970),fill='white')
        with patch.object(poster,'_embedded_text',return_value=[('旧封面大标题',(80,730,820,970))]):
            with self.assertRaises(poster.PosterArtworkRejected):
                poster.compose_poster(art,'新剧名',existing_cover=True)

    def test_reference_lettering_is_removed_without_touching_protected_face(self):
        art=Image.new('RGB',(200,300),'#35787c')
        ImageDraw.Draw(art).rectangle((10,10,70,50),fill='white')
        ImageDraw.Draw(art).rectangle((10,210,170,260),fill='white')
        with patch.object(poster,'_embedded_text',return_value=[
            ('脸旁文字',(10,10,70,50)),('片尾标题',(10,210,170,260))]), \
             patch.object(poster,'face_regions',return_value=[(0,0,90,90)]):
            cleaned,count=poster.clean_reference_lettering(art)
        self.assertEqual(count,1)
        self.assertEqual(cleaned.getpixel((30,30)),art.getpixel((30,30)))
        self.assertNotEqual(cleaned.getpixel((30,230)),art.getpixel((30,230)))
        self.assertEqual(art.getpixel((30,230)),(255,255,255))
        with patch.object(poster,'_embedded_text',return_value=[
            ('脸旁文字',(10,10,70,50)),('片尾标题',(10,210,170,260))]), \
             patch.object(poster,'face_regions',return_value=[(0,0,90,90)]):
            fully_cleaned,count=poster.clean_reference_lettering(art,preserve_faces=False)
        self.assertEqual(count,2)
        self.assertNotEqual(fully_cleaned.getpixel((30,30)),art.getpixel((30,30)))
        self.assertNotEqual(fully_cleaned.getpixel((30,230)),art.getpixel((30,230)))

    def test_generated_title_on_body_is_cleaned_but_face_overlap_is_rejected(self):
        art=Image.new('RGB',(200,300),'#35787c')
        text=[('误生成标题',(10,20,100,50))]
        with patch.object(poster,'face_regions',return_value=[(50,100,150,250)]), \
             patch.object(poster,'subject_regions',return_value=[(0,0,200,300)]):
            cleaned, remaining=poster._erase_embedded_title(art,text)
        self.assertEqual(cleaned.size,art.size)
        self.assertEqual(remaining,[])
        with patch.object(poster,'face_regions',return_value=[(30,10,130,90)]):
            with self.assertRaises(poster.PosterArtworkRejected):
                poster._erase_embedded_title(art,text)

    def test_embedded_title_detection_does_not_crash_on_ocr_text(self):
        art=Image.new('RGB',poster.SIZE,'#35787c')
        self.assertTrue(poster._is_title_area_text([('已有文字',(30,40,300,100))],art))
        self.assertFalse(poster._is_title_area_text([('片尾字幕',(30,900,300,960))],art))

    def test_all_title_pixels_including_shadow_stay_outside_subject(self):
        art=Image.new('RGB',poster.SIZE,'#35787c')
        protected=[(150,350,750,750)]
        with patch.object(poster,'face_regions',return_value=protected):
            output=poster.compose_poster(art,'小厨娘一锅封神')
        self.assertIsNone(ImageChops.difference(art.crop(protected[0]),output.crop(protected[0])).getbbox())
        self.assertIsNotNone(ImageChops.difference(art,output).getbbox())

    def test_title_can_use_lower_body_but_not_face(self):
        art=Image.new('RGB',poster.SIZE,'#35787c')
        face=(0,0,900,650)
        with patch.object(poster,'face_regions',return_value=[face]):
            output=poster.compose_poster(art,'别拿我姐的钱装富')
        self.assertIsNone(ImageChops.difference(art.crop(face),output.crop(face)).getbbox())
        self.assertIsNotNone(ImageChops.difference(art.crop((0,650,900,1200)),
                                                    output.crop((0,650,900,1200))).getbbox())

    def test_full_subject_frame_refuses_to_overlay_text(self):
        with self.assertRaises(ValueError):poster.title_layout(Image.new('RGB',poster.SIZE),'厨娘封神',[(0,0,900,1200)])

class PosterRepairRetryTests(unittest.TestCase):
    def test_face_overlap_regenerates_instead_of_caching_failed_artwork(self):
        from app.storyboard import package_assets
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'input';source.mkdir();out=root/'out';out.mkdir()
            cover=source/'cover.png';Image.new('RGB',(200,300)).save(cover)
            stream=io.BytesIO();Image.new('RGB',(200,300)).save(stream,format='PNG')
            client=Mock(supports_reference_image=True)
            with patch('app.ai_storyboard.routing.image_client',return_value=client), \
                 patch.object(package_assets,'_poster_cover_insights',return_value=''), \
                 patch.object(package_assets,'generate_image',return_value=stream.getvalue()) as generate, \
                 patch.object(package_assets,'compose_poster',side_effect=[poster.PosterArtworkRejected('face'),Image.new('RGB',poster.SIZE)]):
                package_assets.export_poster(source,out,'新剧名','简介',source/'1.mp4',
                                             lambda *_:None,lambda:False,reuse_source=False,require_ai=True)
            self.assertEqual(generate.call_count,2)
            first_prompt=generate.call_args_list[0].args[1]
            second_prompt=generate.call_args_list[1].args[1]
            self.assertNotEqual(first_prompt,second_prompt)
            self.assertIn('针对上次失败的修正',second_prompt)
            self.assertNotIn('《新剧名》',second_prompt)
            self.assertTrue((out/'海报.jpg').is_file())
            self.assertTrue((out/'.delivery-cache/poster-theme.png').is_file())
            self.assertTrue(json.loads((out/'.poster-meta.json').read_text())['aiComplete'])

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

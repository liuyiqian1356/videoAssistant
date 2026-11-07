import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from app.ai_storyboard.work_title import generate_work_identity
from app.storyboard.models import VideoAnalysis
from app.storyboard.package_assets import export_metadata
from app.storyboard.workbench import export_episode
from app.works import WorkRequest
from app import works
from app.ai_storyboard.providers import ProviderError
from app.ui.log_style import log_tags


class EngineeringDeliveryTests(unittest.TestCase):
    def test_synopsis_is_limited_in_both_identity_and_output_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, target = Path(temporary) / '原剧名', Path(temporary) / 'output'
            source.mkdir()
            target.mkdir()
            long_text = '小厨娘带着孩子在宫廷厨房研究新菜品。' * 30
            (source / '简介.txt').write_text(long_text, encoding='utf-8')
            client = Mock()
            client.complete.return_value = json.dumps({'title': '御膳厨娘新人生', 'synopsis': long_text}, ensure_ascii=False)
            with patch('app.ai_storyboard.work_title.chat_client', return_value=client):
                title, summary = generate_work_identity(source, '原剧名', [], lambda: False, lambda *args: None)
            self.assertLessEqual(len(summary), 100)
            export_metadata(source, target, title, [], synopsis=long_text)
            self.assertLessEqual(len((target / '简介.txt').read_text(encoding='utf-8').strip()), 100)

    def test_png_is_published_even_when_chromium_is_unavailable(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            video = folder / '中文作品第1集.mp4'
            video.write_bytes(b'video fingerprint fixture')
            analysis = VideoAnalysis(video, 3, [], [])
            def frame(_video, target, _time):
                Image.new('RGB', (320, 180), '#337799').save(target)
            with patch('app.storyboard.workbench.extract_frame', side_effect=frame), \
                    patch('app.storyboard.workbench.capture_png', side_effect=FileNotFoundError('No browser')):
                episode = export_episode(folder / 'AI分镜工程图', 1, video, analysis, None,
                                         lambda *args: None, lambda: False, title='萌娃厨娘')
            self.assertEqual(episode['renderBackend'], 'local')
            with Image.open(folder / 'AI分镜工程图_第0001集.png') as image:
                self.assertEqual(image.width, 1472)
                self.assertGreaterEqual(image.height, 1050)
            self.assertIn('renderPath', episode)

    def test_engineering_delivery_is_enabled_by_default(self):
        self.assertTrue(WorkRequest(Path('in'), Path('out'), '作品').deliver_engineering)
        self.assertTrue(WorkRequest(Path('in'), Path('out'), '作品').deliver_storyboard)

    def test_missing_text_model_logs_red_warning_and_skips_script(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            request = WorkRequest(root, root, '作品')
            logs = []
            with patch('app.ai_storyboard.routing.chat_client', side_effect=ProviderError('后台尚未启用内置文字模型')), \
                    patch.object(works, 'generate_storyboard') as generate:
                works._deliver_ai_storyboard(request, root, lambda channel, message: logs.append((channel, message)))
            generate.assert_not_called()
            self.assertFalse(list(root.glob('AI分镜_*.md')))
            warning = next(message for channel, message in logs if '不可用' in message)
            self.assertTrue(log_tags(warning))
            self.assertIn('AI 服务配置', warning)

    def test_analysis_failure_does_not_skip_requested_engineering_delivery(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            video = root / '中文作品.mp4'
            video.touch()
            request = WorkRequest(root, root, '作品', mode=works.MODE_NORMAL, deliver_report=False, deliver_storyboard=False)
            episode = {'episode': 1, 'sourcePath': video.name}
            with patch.object(works, 'analyze_video', side_effect=UnicodeDecodeError('gbk', b'\xff', 0, 1, 'invalid')), \
                    patch.object(works, 'probe_duration_seconds', return_value=2), \
                    patch('app.ai_storyboard.routing.vision_client', return_value=None), \
                    patch.object(works.workbench, 'export_episode', return_value=episode) as export, \
                    patch.object(works.workbench, 'export_index', return_value=root / 'index.html'):
                works._run_deliverables(request, [video], root, lambda *args: None, lambda: False)
            self.assertEqual(export.call_count, 1)
            self.assertEqual(export.call_args.args[3].scenes, [])


if __name__ == '__main__':
    unittest.main()

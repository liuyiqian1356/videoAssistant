from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from PIL import Image

from app.storyboard.package_assets import _poster_art_prompt, _poster_cover_insights, export_poster, find_cover_image
from app.storyboard.workbench import _episode_html, FIELDS
from app.storyboard.poster import SIZE, _contrast, _title_block_top, _title_colors, _title_line_options, compose_poster, title_layout


class DeliveryPresentationTests(unittest.TestCase):
    def test_custom_poster_prompt_takes_priority_with_or_without_cover(self):
        instruction = '雨夜冷蓝色调，主角站在画面右侧'
        for reference in (False, True):
            with self.subTest(reference=reference):
                prompt = _poster_art_prompt('剧名', '简介', reference=reference, extra_prompt=instruction)
                self.assertTrue(prompt.startswith(f'【最高优先级：用户补充提示词】{instruction}'))
                self.assertIn('若与用户补充提示词冲突，以用户补充提示词为准', prompt)
                self.assertTrue(prompt.endswith(instruction))
                self.assertIn('剧名由程序后期添加', prompt)
                self.assertNotIn('《剧名》', prompt)

    def test_long_titles_split_evenly_and_single_line_moves_lower(self):
        self.assertEqual(_title_line_options('一二三四五六七八九'), [['一二三四', '五六七八九']])
        self.assertEqual(_title_line_options('一二三四五六七八九十'), [['一二三四五', '六七八九十']])
        self.assertGreater(_title_block_top(240, 1, 80), (240 - 88) // 2)
        self.assertEqual(_title_block_top(240, 2, 80), (240 - 176) // 2)

    def test_cover_ocr_receives_path_object(self):
        with tempfile.TemporaryDirectory() as folder:
            cover = Path(folder) / 'cover.jpg'
            Image.new('RGB', (200, 300)).save(cover)
            with patch('app.ocr_rename.engine.extract_text', return_value='主角') as ocr, \
                    patch('app.ai_storyboard.routing.vision_client', side_effect=RuntimeError('offline')):
                insight = _poster_cover_insights(cover, '剧名', '简介', lambda *_: None, lambda: False)
            ocr.assert_called_once_with(cover)
            self.assertIn('原封面含标题或文案', insight)
            self.assertNotIn('主角', insight)

    def test_title_palette_follows_artwork_and_remains_readable(self):
        mask = Image.new('L', SIZE, 255)
        palettes = {}
        for name, background in [('red', (149, 46, 66)), ('blue', (36, 74, 120)),
                                 ('green', (58, 116, 94)), ('gray', (136, 136, 136))]:
            top, bottom, _, _ = _title_colors(Image.new('RGB', SIZE, background), mask, '剧情新世界')
            self.assertGreaterEqual(min(_contrast(top, background), _contrast(bottom, background)), 3)
            palettes[name] = top
        self.assertGreater(palettes['red'][0], palettes['red'][2])
        self.assertGreater(palettes['blue'][2], palettes['blue'][0])
        self.assertGreater(palettes['green'][1], palettes['green'][0])

    def test_title_size_varies_with_artwork_but_stays_moderate(self):
        protected = [(0, 200, 900, 650)]
        sizes = [title_layout(Image.new('RGB', SIZE, color), '别拿我姐的钱装富', protected)[2]
                 for color in ('#952e42', '#244a78', '#3a745e')]
        self.assertTrue(all(80 <= size <= 118 for size in sizes))
        self.assertGreater(len(set(sizes)), 1)

    def test_english_cover_and_other_portrait_images_are_found(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Image.new('RGB', (300, 500), 'red').save(root / 'scene.png')
            Image.new('RGB', (800, 400), 'blue').save(root / 'frame.jpg')
            self.assertEqual(find_cover_image(root), root / 'scene.png')
            Image.new('RGB', (200, 300), 'green').save(root / 'cover.jgp', format='JPEG')
            self.assertEqual(find_cover_image(root), root / 'cover.jgp')

    def test_cover_is_preserved_when_image_model_cannot_accept_reference(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, target = root / 'source', root / 'output'
            source.mkdir()
            target.mkdir()
            Image.new('RGB', (300, 500), 'red').save(source / 'cover.png')
            logs = []
            with patch('app.ai_storyboard.routing.image_client', return_value=SimpleNamespace(supports_reference_image=False)), \
                    patch('app.storyboard.package_assets.generate_image', side_effect=AssertionError('must not invent characters')), \
                    patch('app.storyboard.package_assets.compose_poster', return_value=Image.new('RGB', (900, 1200))) as compose:
                export_poster(source, target, '新剧名', '简介', source / 'a.mp4',
                              lambda _channel, message: logs.append(message), lambda: False,
                              reuse_source=False, require_ai=True)
            self.assertTrue((target / '海报.jpg').is_file())
            self.assertTrue(compose.call_args.kwargs['existing_cover'])
            self.assertTrue(any('cover.png' in message for message in logs))

    def test_large_cover_headline_uses_video_frame_when_image_model_unavailable(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, target = root / 'source', root / 'output'
            source.mkdir()
            target.mkdir()
            Image.new('RGB', (900, 1200), '#35787c').save(source / 'cover.png')
            frame = Image.new('RGB', SIZE, '#417c98')
            logs = []
            with patch('app.ai_storyboard.routing.image_client',
                       return_value=SimpleNamespace(supports_reference_image=False)), \
                 patch('app.storyboard.poster._embedded_text',
                       side_effect=[[('旧标题', (80, 730, 820, 970))], [], []]), \
                 patch('app.storyboard.package_assets.select_theme_frame', return_value=frame) as select:
                with self.assertRaisesRegex(RuntimeError, '可修复重试'):
                    export_poster(source, target, '新剧名', '简介', source / 'a.mp4',
                                  lambda _channel, message: logs.append(message), lambda: False,
                                  reuse_source=False, require_ai=True)
            select.assert_called_once()
            self.assertTrue((target / '海报.jpg').is_file())
            self.assertTrue(any('改从视频画面重新制作' in message for message in logs))

    def test_new_cover_invalidates_old_poster(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, target = root / 'source', root / 'output'
            source.mkdir()
            target.mkdir()
            video = source / 'a.mp4'
            with patch('app.storyboard.package_assets.compose_poster', return_value=Image.new('RGB', (900, 1200))) as compose, \
                    patch('app.ai_storyboard.routing.image_client', return_value=SimpleNamespace(supports_reference_image=False)), \
                    patch('app.storyboard.package_assets.generate_image', side_effect=RuntimeError('unavailable')), \
                    patch('app.storyboard.package_assets.select_theme_frame', return_value=Image.new('RGB', (900, 1200))):
                export_poster(source, target, '新剧名', '简介', video, lambda *_: None, lambda: False, reuse_source=False)
                Image.new('RGB', (300, 500), 'red').save(source / 'cover.png')
                export_poster(source, target, '新剧名', '简介', video, lambda *_: None, lambda: False, reuse_source=False)
            self.assertEqual(compose.call_count, 2)
            self.assertTrue(compose.call_args.kwargs['existing_cover'])

    def test_title_is_drawn_over_artwork_without_background_panel(self):
        theme = Image.new('RGB', (900, 1200), '#417c98')
        # A patterned header detects both solid panels and blurred extensions.
        for x in range(900):
            for y in range(0, 100, 10):
                theme.putpixel((x, y), (x % 255, y, 130))
        poster = compose_poster(theme, '萌娃厨娘')
        self.assertEqual(poster.size, theme.size)
        for point in ((0, 0), (20, 50), (850, 90), (450, 850)):
            self.assertEqual(poster.getpixel(point), theme.getpixel(point))

    def test_old_draft_is_upgraded_using_theme_cover_and_then_reused(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder) / 'source', Path(folder) / 'output'
            source.mkdir()
            target.mkdir()
            cover = source / '海报.jpg'
            Image.new('RGB', (200, 300), 'red').save(cover)
            original = cover.read_bytes()
            Image.new('RGB', (100, 100), 'black').save(target / '海报.jpg')
            with patch('app.storyboard.package_assets.compose_poster', return_value=Image.new('RGB', (900, 1200), 'gold')) as compose, \
                    patch('app.ai_storyboard.routing.image_client', return_value=SimpleNamespace(supports_reference_image=False)):
                export_poster(source, target, '新剧名', '简介', source / 'a.mp4', lambda *args: None, lambda: False, reuse_source=False)
                self.assertEqual(compose.call_args.args[1], '新剧名')
                self.assertTrue(compose.call_args.kwargs['existing_cover'])
                export_poster(source, target, '新剧名', '简介', source / 'a.mp4', lambda *args: None, lambda: False, reuse_source=False)
                self.assertEqual(compose.call_count, 1)
            self.assertEqual(cover.read_bytes(), original)
            with Image.open(target / '海报.jpg') as image:
                self.assertEqual(image.size, (900, 1200))

    def test_cancelled_poster_does_not_replace_existing_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Image.new('RGB', (100, 100), 'black').save(root / '海报.jpg')
            original = (root / '海报.jpg').read_bytes()
            export_poster(root, root, '新剧名', '', root / 'a.mp4', lambda *args: None, lambda: True)
            self.assertEqual((root / '海报.jpg').read_bytes(), original)

    def test_toolbar_and_embedded_data_escape_untrusted_titles(self):
        episode = {'episode': 1, 'workTitle': '</script><img src=x>', 'sourcePath': 'a.mp4', 'durationMs': 2000,
                   'shots': [{'index': 1, 'previewPath': 'preview.jpg', 'referencePaths': ['a.jpg'] * 4,
                              'analysis': {**dict.fromkeys(FIELDS, ''), 'segment_title': '镜头1'},
                              'startMs': 0, 'endMs': 2000, 'anchorPercent': 25}]}
        markup = _episode_html(episode)
        self.assertIn('id="export-data"', markup)
        self.assertIn('id="shot-search"', markup)
        self.assertIn('id="materials-view"', markup)
        self.assertNotIn('</script><img src=x>', markup)
        self.assertIn('\\u003c/script>', markup)


if __name__ == '__main__':
    unittest.main()

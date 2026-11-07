from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from PIL import Image

from app.storyboard.package_assets import export_poster
from app.storyboard.workbench import _episode_html, FIELDS
from app.storyboard.poster import compose_poster


class DeliveryPresentationTests(unittest.TestCase):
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

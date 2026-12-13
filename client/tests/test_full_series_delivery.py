"""Full-series delivery follows the final segment timeline."""
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from app import works


class FullSeriesDeliveryTests(unittest.TestCase):
    def test_delivery_uses_segments_and_unsplit_film(self):
        for duration, count in ((3600, 3), (300, 1)):
            with self.subTest(duration=duration), tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
                root = Path(tmp)
                sources = [root / 'a.mp4', root / 'b.mp4']
                master = root / 'master.mp4'
                film = root / 'film.mp4'
                segments = [root / f'segment-{i}.mp4' for i in range(count)]
                film.write_bytes(b'film')
                for segment in segments:segment.write_bytes(b'segment')
                req = works.WorkRequest(root, root / 'output', '新剧名', mode=works.MODE_SMART_DEDUP,
                    generated_synopsis='简介', video_settings=works.VideoSettings(merge_full_series=True,long_video_segment_minutes=10))
                stack.enter_context(patch.object(works, 'list_videos', return_value=sources))
                stack.enter_context(patch.object(works, 'executable', return_value='ffmpeg'))
                stack.enter_context(patch.object(works, 'prepare_full_series', return_value=[master]))
                stack.enter_context(patch.object(works, 'process_video', return_value=film))
                stack.enter_context(patch.object(works, 'probe', return_value={'duration': duration}))
                slicer = stack.enter_context(patch.object(works, 'slice_video', return_value=segments))
                assets = stack.enter_context(patch.object(works, '_deliver_video_assets'))
                delivery = stack.enter_context(patch.object(works, '_run_deliverables'))
                works.run_work(req, lambda *_: None)
                expected = [root/f'新剧名 - 第{i}集.mp4' for i in range(1,count+1)]
                self.assertEqual(delivery.call_args.args[1], expected)
                self.assertEqual([c.args[1] for c in assets.call_args_list], expected)
                self.assertEqual([c.args[3] for c in assets.call_args_list], list(range(1, count + 1)))
                self.assertEqual(slicer.call_count, int(count > 1))

    def test_failed_segmentation_does_not_deliver_master_as_episode(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            req = works.WorkRequest(root, root / 'output', '新剧名', mode=works.MODE_SMART_DEDUP,
                generated_synopsis='简介', video_settings=works.VideoSettings(merge_full_series=True,long_video_segment_minutes=10))
            stack.enter_context(patch.object(works, 'list_videos', return_value=[root/'a.mp4']))
            stack.enter_context(patch.object(works, 'executable', return_value='ffmpeg'))
            stack.enter_context(patch.object(works, 'process_video', return_value=root/'film.mp4'))
            stack.enter_context(patch.object(works, 'probe', return_value={'duration': 3600}))
            stack.enter_context(patch.object(works, 'slice_video', side_effect=RuntimeError('disk full')))
            delivery = stack.enter_context(patch.object(works, '_run_deliverables'))
            works.run_work(req, lambda *_: None)
            delivery.assert_not_called()

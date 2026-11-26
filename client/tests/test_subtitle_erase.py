"""Safety boundaries for the full-video subtitle path."""
import unittest
from types import SimpleNamespace
import numpy as np
from app.subtitle_erase.engine import repair_frame
from app.dedup.processor import VideoSettings

class SubtitleEraseTests(unittest.TestCase):
    def test_disabled_by_default_and_region_validated(self):
        self.assertFalse(VideoSettings().erase_subtitles)
        for top, bottom in ((90,60),(-1,98),(0,101),(60,60)):
            with self.assertRaises(ValueError):
                VideoSettings(subtitle_top=top,subtitle_bottom=bottom).validate()

    def test_empty_detection_preserves_every_pixel(self):
        frame=np.random.default_rng(1).integers(0,256,(240,320,3),dtype=np.uint8)
        ocr=lambda image: SimpleNamespace(txts=None)
        out,count,residual=repair_frame(frame,None,ocr,60,98)
        np.testing.assert_array_equal(out,frame)
        self.assertEqual((count,residual),(0,[]))

    def test_repair_preserves_face_area_and_reports_persistent_text(self):
        frame=np.full((240,320,3),120,dtype=np.uint8)
        box=np.array([[50,35],[180,35],[180,55],[50,55]])
        ocr=lambda image: SimpleNamespace(txts=['字幕内容'],boxes=[box],scores=[.99])
        class Model:
            def run(self,*args):
                return [np.full((1,3,512,512),80,dtype=np.float32)]
        out,count,residual=repair_frame(frame,Model(),ocr,60,98)
        np.testing.assert_array_equal(out[:140],frame[:140])
        self.assertEqual(count,1)
        self.assertEqual(residual,['字幕内容'])
        self.assertTrue(np.any(out[180:195]!=frame[180:195]))

    def test_invalid_model_pixels_fail(self):
        frame=np.full((240,320,3),120,dtype=np.uint8)
        ocr=lambda image: SimpleNamespace(txts=['字幕内容'],
            boxes=[np.array([[50,35],[180,35],[180,55],[50,55]])],scores=[.99])
        class Model:
            def run(self,*args):
                return [np.full((1,3,512,512),np.nan,dtype=np.float32)]
        with self.assertRaisesRegex(RuntimeError,'无效像素'):
            repair_frame(frame,Model(),ocr,60,98)

    def test_cancel_and_missing_model_are_recorded_and_release_lock(self):
        import tempfile, json
        from pathlib import Path
        from unittest.mock import patch
        from app.subtitle_erase.engine import erase_video
        from app.dedup.processor import ProcessingCancelled
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            report=root/'report.json'
            args=(root/'source.mp4',root/'target.mp4',VideoSettings(),
                  lambda:True,lambda _:None,lambda _:None,report)
            with self.assertRaises(ProcessingCancelled):
                erase_video(*args)
            self.assertEqual(json.loads(report.read_text())['status'],'cancelled')
            args=(*args[:3],lambda:False,*args[4:])
            with patch('app.subtitle_erase.engine.resources',side_effect=RuntimeError('model missing')):
                with self.assertRaisesRegex(RuntimeError,'model missing'):
                    erase_video(*args)
            data=json.loads(report.read_text())
            self.assertEqual(data['status'],'failed')
            self.assertIn('model missing',data['error'])
            self.assertFalse((root/'target.mp4').exists())

import tempfile
import subprocess
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from app import subtitle_workbench as sub
from app.media_tools import executable
from app.process_utils import hidden_process_options


class SubtitleTests(unittest.TestCase):
    def test_srt_vtt_roundtrip_and_legacy_encoding(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'中文.srt'
            original=[sub.Cue(.2,1.5,'你好\n第二行'),sub.Cue(2,3,'结尾')]
            path.write_bytes(sub.srt(original).encode('gb18030'))
            self.assertEqual(sub.read_subtitles(path),original)
            path.write_text('WEBVTT\n\nNOTE ignored\ncomment\n\ncue-id\n00:01.100 --> 00:02.900 align:center\n<b>对白</b>\n',encoding='utf-8')
            self.assertEqual(sub.read_subtitles(path),[sub.Cue(1.1,2.9,'对白')])

    def test_invalid_ranges_and_overlaps_never_silently_change_timing(self):
        for cues in ([sub.Cue(2,1,'x')],[sub.Cue(0,2,'x'),sub.Cue(1,3,'y')],[sub.Cue(float('nan'),3,'x')]):
            with self.assertRaises(ValueError):sub.srt(cues)
        with self.assertRaises(ValueError):sub.validate([sub.Cue(0,5,'x')],4)
        with self.assertRaises(ValueError):sub.shift([sub.Cue(0,1,'x')],-.1)
        self.assertEqual(sub.shift([sub.Cue(0,1,'x')],.5)[0].start,.5)

    def test_overlapping_import_can_be_corrected_before_export(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'overlap.srt';path.write_text('1\n00:00:00,000 --> 00:00:02,000\n甲\n\n2\n00:00:01,500 --> 00:00:03,000\n乙\n',encoding='utf-8')
            cues=sub.read_subtitles(path)
            self.assertEqual(len(cues),2)
            with self.assertRaisesRegex(ValueError,'重叠'):sub.srt(cues)
            cues[1].start=2
            self.assertIn('乙',sub.srt(cues))

    def test_ass_portrait_style_and_text_are_data(self):
        ass=sub.ass([sub.Cue(0,1,r'{\pos(1,1)}text'+'\nnext')],sub.Style(size=35,color='#12ABEF',position='顶部'),720,1280)
        self.assertIn('Noto Sans CJK SC',ass)
        self.assertIn('PlayResX: 405',ass);self.assertIn('&H00EFAB12',ass)
        self.assertIn(r'\{\\pos(1,1)\}text\Nnext',ass)
        with self.assertRaises(ValueError):sub.ass([sub.Cue(0,1,'x')],sub.Style(size=999))
        with self.assertRaises(ValueError):sub.ass([sub.Cue(0,1,'x')],sub.Style(color='#FFFFFF,broken'))

    def test_whisper_cancel_does_not_wait_for_busy_model(self):
        from app.storyboard import transcript
        lock=threading.Lock();lock.acquire()
        with patch.object(transcript,'_lock',lock):
            with self.assertRaises(sub.ProcessingCancelled):transcript.transcribe(Path('unused'),should_stop=lambda:True)
        lock.release()

    def test_actual_burn_unicode_paths_bitrate_audio_and_atomic_cancel(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/"中文字幕 ' 目录";root.mkdir();source=root/'原视频.mp4';target=root/'字幕视频.mp4'
            subprocess.run([executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i','color=c=blue:s=320x240:r=25:d=2','-f','lavfi','-i','sine=frequency=600:duration=2','-c:v','libx264','-c:a','aac','-shortest',str(source)],check=True,capture_output=True,**hidden_process_options())
            cue=[sub.Cue(.1,1.9,'Subtitle 测试')];before=source.read_bytes();logs=[]
            sub.burn(source,target,cue,stop=lambda:False,log=logs.append)
            import cv2
            cap=cv2.VideoCapture(str(target))
            try:
                cap.set(cv2.CAP_PROP_POS_MSEC,0);ok,blank=cap.read();self.assertTrue(ok)
                cap.set(cv2.CAP_PROP_POS_MSEC,600);ok,caption=cap.read();self.assertTrue(ok)
                # Both renderers anti-alias glyphs; measure visible ink rather
                # than a platform-specific count of near-white pixel cores.
                self.assertLess(int(((blank[:,:,1]>80)&(blank[:,:,2]>80)).sum()),10)
                self.assertGreater(int(((caption[:,:,1]>80)&(caption[:,:,2]>80)).sum()),50)
            finally:cap.release()
            info=sub.probe(target)
            self.assertTrue(info['has_audio']);self.assertGreaterEqual(info['bit_rate'],4_000_000);self.assertLess(abs(info['duration']-2),.15)
            self.assertEqual((info['width'],info['height']),(320,240));self.assertEqual(source.read_bytes(),before)
            with patch('app.dedup.encoding.encode',side_effect=RuntimeError('injected failure')):
                previous=target.read_bytes()
                with self.assertRaisesRegex(RuntimeError,'injected'):sub.burn(source,target,cue)
                self.assertEqual(target.read_bytes(),previous)
            with self.assertRaises(sub.ProcessingCancelled):sub.burn(source,target,cue,stop=lambda:True)
            with self.assertRaises(ValueError):sub.burn(source,source,cue)
            self.assertFalse(list(root.glob('.subtitle-*')))

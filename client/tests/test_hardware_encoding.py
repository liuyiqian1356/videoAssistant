import unittest
from unittest.mock import patch
from app.dedup import encoding
from app.dedup.processor import ProcessingCancelled,quality_args

class HardwareTests(unittest.TestCase):
    def setUp(self):
        encoding._DISABLED.clear()
        self.command=['ffmpeg','-i','source.mp4','-vf','unsharp=5:5:.3','-c:v','libx264',*quality_args(),'-c:a','aac','output.mp4']

    def test_hardware_low_bitrate_is_reencoded_on_cpu(self):
        calls=[];values=iter([{'bit_rate':2_000_000},{'bit_rate':6_000_000}])
        with patch.object(encoding,'select',return_value='h264_nvenc'),patch.object(encoding,'identity',return_value=('fixture',1)):
            result=encoding.encode(self.command,lambda command:calls.append(command),lambda:next(values))
        self.assertEqual(len(calls),2)
        self.assertIn('h264_nvenc',calls[0]);self.assertEqual(calls[1],self.command)
        self.assertEqual(result['bit_rate'],6_000_000)
        self.assertIn('unsharp=5:5:.3',calls[0])
        self.assertNotIn('-x264-params',calls[0])

    def test_device_failure_falls_back_and_preserves_audio_options(self):
        calls=[]
        def run(command):
            calls.append(command)
            if 'h264_nvenc' in command:raise RuntimeError('device lost')
        with patch.object(encoding,'select',return_value='h264_nvenc'),patch.object(encoding,'identity',return_value=('fixture',1)):
            encoding.encode(self.command,run,lambda:{'bit_rate':6_000_000})
        self.assertEqual(len(calls),2)
        self.assertIn('-c:a',calls[0]);self.assertIn('aac',calls[0])
        self.assertIn((('fixture',1),'h264_nvenc'),encoding._DISABLED)

    def test_cancel_does_not_restart_on_cpu_and_releases_slot(self):
        with patch.object(encoding,'select',return_value='h264_nvenc'):
            with self.assertRaises(ProcessingCancelled):
                encoding.encode(self.command,lambda command:(_ for _ in ()).throw(ProcessingCancelled()),lambda:{})
        self.assertTrue(encoding._SLOT.acquire(blocking=False));encoding._SLOT.release()

    def test_cpu_choice_never_probes_hardware(self):
        with patch.object(encoding,'select',side_effect=AssertionError('unexpected hardware probe')):
            encoding.encode(self.command,lambda _:None,lambda:{'bit_rate':6_000_000},mode='cpu')

    def test_cpu_cannot_publish_under_minimum_bitrate(self):
        with self.assertRaisesRegex(RuntimeError,'4 Mbps'):
            encoding.encode(self.command,lambda _:None,lambda:{'bit_rate':3_900_000},mode='cpu')

    def test_hardware_accepts_four_mbps_floor_regardless_of_target(self):
        for rate in (4_000_000,4_500_000,5_220_000):
            with self.subTest(rate=rate):
                calls=[]
                with patch.object(encoding,'select',return_value='h264_videotoolbox'):
                    result=encoding.encode(self.command,lambda command:calls.append(command),lambda:{'bit_rate':rate})
                self.assertEqual(result['bit_rate'],rate)
                self.assertEqual(len(calls),1)
                self.assertIn('h264_videotoolbox',calls[0])
                self.assertEqual(encoding._DISABLED,{})

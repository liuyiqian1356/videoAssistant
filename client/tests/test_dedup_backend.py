import unittest
from unittest.mock import patch
from app.dedup import backend,encoding


class BackendTests(unittest.TestCase):
    def test_os_never_auto_enables_r50(self):
        for system,machine in (('win32','AMD64'),('win32','ARM64'),('darwin','arm64'),('darwin','x86_64'),('linux','x86_64')):
            for strategy in ('fixed','adaptive'):
                with self.subTest(system=system,machine=machine,strategy=strategy):
                    info=backend.describe(strategy,system=system,machine=machine)
                    self.assertEqual(info['engine'],'ffmpeg');self.assertFalse(info['nativeR50'])
                    self.assertEqual(info['nativeR50Status'],'not_integrated')
        with self.assertRaisesRegex(ValueError,'未集成R50'):backend.describe('r50',system='win32')

    def test_gpu_choices_are_explicit_and_unknown_system_is_cpu(self):
        self.assertEqual(backend.hardware_candidates('darwin'),('h264_videotoolbox',))
        self.assertEqual(backend.hardware_candidates('win32'),('h264_nvenc','h264_qsv','h264_amf'))
        self.assertEqual(backend.hardware_candidates('unknown'),())
        with patch('app.dedup.backend.sys.platform','unknown'),patch.object(encoding,'identity',return_value=('fixture',1)),patch.object(encoding.subprocess,'run',side_effect=AssertionError('unexpected device launch')):
            self.assertIsNone(encoding.select('ffmpeg',(320,180),6000000,'fast',lambda _:None))

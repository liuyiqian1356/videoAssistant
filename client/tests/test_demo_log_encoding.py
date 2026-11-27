import locale
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app.browser_capture import _runtime_log


class DemoLogEncodingTests(unittest.TestCase):
    def test_native_utf8_output_is_read_under_windows_gbk_locale(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(locale,'getencoding',return_value='cp936'):
            for name in ('browser','worker','encoder'):
                with self.subTest(name=name), _runtime_log(Path(tmp)/(name+'.log')) as stream:
                    os.write(stream.fileno(),'工作台自动导览\nDEMO_PROGRESS=50\n'.encode('utf-8'))
                    stream.seek(0)
                    text=stream.read()
                    self.assertIn('工作台自动导览',text)
                    self.assertIn('DEMO_PROGRESS=50',text)
                    # A poll can land in the middle of the next UTF-8 character.
                    os.write(stream.fileno(),b'\xe5\x9b')
                    stream.seek(0)
                    self.assertIn('DEMO_PROGRESS=50',stream.read())
                    os.write(stream.fileno(),b'\xbe\n')
                    stream.seek(0)
                    self.assertIn('图',stream.read())

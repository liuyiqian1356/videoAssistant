import json
import tempfile
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import numpy as np
from app import audio_separation as audio
from app.media_tools import executable
from app.process_utils import hidden_process_options

class AudioSeparationTests(unittest.TestCase):
    def test_unknown_model_never_uses_guessed_contract(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'model.onnx';p.write_bytes(b'unknown')
            with self.assertRaisesRegex(ValueError,'摘要不匹配'):audio.model_info(p)
    def test_spectral_clock_and_inverse_preserve_two_channels(self):
        size=audio.HOP*(audio.DIM_T-1);rng=np.random.default_rng(3);wave=rng.normal(0,.05,(2,size)).astype(np.float32)
        spec=audio._stft(wave);self.assertEqual(spec.shape,(1,4,3072,256))
        restored=audio._istft(spec);self.assertEqual(restored.shape,wave.shape)
        self.assertLess(float(np.mean((wave-restored)**2)),.000003)
    def test_real_media_export_reconstruction_cache_and_cancel(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'中文音频.wav';model=root/'fixture.onnx';model.write_bytes(b'fixture')
            subprocess.run([executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i','sine=frequency=500:duration=0.6','-ac','2',str(source)],check=True,capture_output=True,**hidden_process_options())
            class Session:
                def run(self,outputs,feeds):return [next(iter(feeds.values()))*.7]
            info={'sha256':'fixture'}
            with patch.object(audio,'model_info',return_value=info),patch.object(audio,'_session',return_value=(Session(),'input')):
                result=audio.separate(source,root/'out',model,denoise=False)
                report=json.loads(result['report'].read_text(encoding='utf-8'))
                self.assertLessEqual(report['reconstructionMaxError'],2e-6);self.assertEqual(report['samples'],26460)
                cached=audio.separate(source,root/'out',model,denoise=False);self.assertTrue(cached['reused'])
                before=result['vocals'].read_bytes()
                with self.assertRaises(audio.ProcessingCancelled):audio.separate(source,root/'out',model,stop=lambda:True)
                self.assertEqual(before,result['vocals'].read_bytes())
                result['instrumental'].write_bytes(b'bad')
                fixed=audio.separate(source,root/'out',model,denoise=False);self.assertFalse(fixed['reused']);self.assertNotEqual(fixed['folder'],result['folder'])

import dataclasses
import json
import math
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app import smart_retime
from app.dedup import processor
from app.storyboard.models import TranscriptSegment

from app.media_tools import executable
try:
    TEST_FFMPEG=executable('ffmpeg');TEST_FFPROBE=executable('ffprobe')
except FileNotFoundError:
    TEST_FFMPEG=TEST_FFPROBE=None


class RetimePlanTests(unittest.TestCase):
    def test_cuts_stay_in_silence_outside_protected_dialogue_and_within_budget(self):
        p=smart_retime.plan(30,'30000/1001',[(0,10),(14,30)],[(10,14)],maximum=8)
        rate=float(__import__('fractions').Fraction(p['fps']))
        self.assertTrue(p['cuts'])
        for a,b in p['cuts']:
            self.assertGreaterEqual(a/rate,10.4);self.assertLessEqual(b/rate,13.7)
        self.assertLessEqual(sum((b-a)/rate for a,b in p['cuts']),1.5)
        self.assertEqual(p['frames'],sum(b-a for a,b in p['ranges']))
        self.assertAlmostEqual(smart_retime.source_at(p,p['seconds']-.1),30-.1,delta=.05)
    def test_low_coverage_and_non_silent_gaps_are_not_cut(self):
        self.assertEqual(smart_retime.plan(30,25,[(0,2)],[(3,20)])['cuts'],[])
        self.assertEqual(smart_retime.plan(30,25,[(0,10),(14,30)],[])['cuts'],[])
    def test_invalid_transcript_never_produces_a_plan(self):
        with self.assertRaises(ValueError):smart_retime.plan(30,25,[(5,2)],[(3,20)])
        with self.assertRaises(ValueError):smart_retime.plan(30,25,[(0,float('nan'))],[])


@unittest.skipUnless(TEST_FFMPEG and TEST_FFPROBE,'requires FFmpeg')
class RealRetimeTests(unittest.TestCase):
    def test_single_encode_source_mapping_audio_and_cache(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'原始 中文.mp4';out=root/'成片';out.mkdir()
            ffmpeg=TEST_FFMPEG
            audio='aevalsrc=if(between(t\\,6\\,10)\\,0\\,0.3*sin(2*PI*(440*t+15*t*t))):s=48000:d=16'
            subprocess.run([ffmpeg,'-v','error','-y','-f','lavfi','-i','testsrc2=s=160x96:r=25:d=16',
                '-f','lavfi','-i',audio,'-c:v','libx264','-preset','ultrafast','-c:a','aac','-shortest',str(source)],check=True,capture_output=True)
            settings=processor.VideoSettings(smart_retime=True,auto_quality=False,encoder_mode='cpu',encoder_preset='fast',sharpen=0)
            cues=[TranscriptSegment(0,6,'第一段台词'),TranscriptSegment(10,16,'第二段台词')]
            with patch('app.storyboard.transcript.transcribe',return_value=cues) as transcribe:
                result=processor.process_video(source,out,processor.NORMAL,settings,filename='最终.mp4')
                info=processor.probe(result);plan=json.loads(result.with_suffix('.smart-retime.json').read_text())
                self.assertTrue(plan['cuts']);self.assertLess(info['duration'],15.5)
                self.assertAlmostEqual(info['duration'],plan['seconds'],delta=.13)
                self.assertGreaterEqual(info['bit_rate'],4_000_000);processor.validate_av_timeline(info)
                # Actual post-cut audio must correspond to the mapped source time.
                import numpy as np
                for at in (3.0,12.0):
                    raw=subprocess.run([ffmpeg,'-v','error','-ss',str(at-.05),'-i',str(result),'-t','0.1','-vn','-ar','48000','-ac','1','-f','f32le','pipe:1'],capture_output=True,check=True).stdout
                    samples=np.frombuffer(raw,dtype='<f4');spectrum=np.abs(np.fft.rfft(samples*np.hanning(len(samples))))
                    frequency=np.fft.rfftfreq(len(samples),1/48000)[int(np.argmax(spectrum))]
                    expected=440+30*smart_retime.source_at(plan,at)
                    self.assertAlmostEqual(frequency,expected,delta=12)
                processor.process_video(source,out,processor.NORMAL,settings,filename='第二次.mp4')
                self.assertEqual(transcribe.call_count,1)
    def test_retime_combines_with_adaptive_plan_and_keeps_original_time_map(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'source.mp4';ffmpeg=TEST_FFMPEG
            subprocess.run([ffmpeg,'-v','error','-y','-f','lavfi','-i','testsrc2=s=160x96:r=25:d=12','-f','lavfi','-i','aevalsrc=if(between(t\\,4\\,7)\\,0\\,0.2*sin(2*PI*440*t)):s=48000:d=12','-c:v','libx264','-preset','ultrafast','-c:a','aac','-shortest',str(source)],check=True,capture_output=True)
            settings=processor.VideoSettings(smart_retime=True,dedup_strategy='adaptive',speed=1.02,auto_quality=False,encoder_mode='cpu',encoder_preset='fast')
            with patch('app.storyboard.transcript.transcribe',return_value=[TranscriptSegment(0,4,'台词'),TranscriptSegment(7,12,'台词')]):
                result=processor.process_video(source,root/'out',processor.SMART,settings,filename='adaptive.mp4')
            receipt=json.loads(result.with_suffix('.dedup-report.json').read_text())
            self.assertFalse(receipt['diagnostics']['qualityFailures'])
            self.assertTrue(list((root/'out/.dedup-cache').glob('*/plan.json')))
            self.assertLess(processor.probe(result)['duration'],12)

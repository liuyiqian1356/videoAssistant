"""Real AAC boundary regression: cumulative padding must not shift later pulses."""
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
from app.media_tools import executable
from app.video_merge import merge_episode_group
from app.dedup.processor import probe, validate_av_timeline


class MergeTimelineTests(unittest.TestCase):
    def test_repeated_aac_inputs_keep_late_audio_on_video_frame_grid(self):
        ff=executable('ffmpeg')
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'input.mp4'
            subprocess.run([ff,'-v','error','-y','-f','lavfi','-i',
                "color=black:s=96x64:r=30:d=0.233333333,drawbox=color=white:t=fill:enable='lt(t,0.05)'",
                '-f','lavfi','-i',r'aevalsrc=if(lt(t\,0.05)\,0.8*sin(2*PI*1000*t)\,0):s=48000:d=0.233333333',
                '-c:v','libx264','-bf','0','-c:a','aac',str(source)],check=True,capture_output=True)
            # Exercise the same previous-episode tail trimming used by duplicate removal.
            target=merge_episode_group([source]*18,root/'merged.mp4',
                                       tail_trims=[1/30]*17+[0])
            validate_av_timeline(probe(target))
            video=np.frombuffer(subprocess.check_output([ff,'-v','error','-i',str(target),'-an','-vf','scale=1:1','-f','rawvideo','-pix_fmt','gray','pipe:1']),np.uint8)>150
            starts=np.where(video & ~np.r_[False,video[:-1]])[0]/30
            raw=subprocess.check_output([ff,'-v','error','-i',str(target),'-vn','-ac','1','-ar','48000','-f','f32le','pipe:1'])
            samples=np.frombuffer(raw,np.float32);n=len(samples)//240
            loud=np.sqrt((samples[:n*240].reshape(-1,240)**2).mean(axis=1))>.12
            pulses=np.where(loud & ~np.r_[False,loud[:-1]])[0]*.005
            self.assertEqual(len(starts),18);self.assertEqual(len(pulses),18)
            self.assertLess(float(np.max(abs(starts-pulses))),.02)

    def test_timestamp_drift_reports_specific_difference(self):
        with self.assertRaisesRegex(RuntimeError,'差 \\+1.500 秒'):
            validate_av_timeline(dict(has_audio=True,video_duration=120,audio_duration=121.5))

import dataclasses
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from app.dedup import adaptive
from app.dedup.processor import VideoSettings,PRESETS,SMART,DEEP,NORMAL,process_video,probe,validate_av_timeline,ProcessingCancelled
from app.media_tools import executable


class AdaptiveDedupTests(unittest.TestCase):
    def fixture(self,root,duration=26,fps='25',audio=True):
        source=root/'含中文 source.mp4';ff=executable('ffmpeg')
        command=[ff,'-v','error','-y','-f','lavfi','-i',f'testsrc2=s=160x96:r={fps}:d={duration}']
        if audio:command+=['-f','lavfi','-i',f'sine=frequency=900:sample_rate=48000:duration={duration}']
        subprocess.run([*command,'-c:v','libx264','-c:a','aac',str(source)],check=True,capture_output=True)
        return source

    def test_frozen_plan_frame_clock_and_changed_source_identity(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=self.fixture(root,fps='30000/1001');settings=dataclasses.replace(PRESETS[DEEP],dedup_strategy='adaptive',auto_quality=False,encoder_mode='cpu');info=probe(source)
            plan,folder=adaptive.prepare(source,info,settings,DEEP,root,lambda:False,lambda _:None)
            self.assertGreater(len(plan['segments']),1)
            cached,_=adaptive.prepare(source,info,settings,DEEP,root,lambda:False,lambda _:None)
            self.assertEqual(plan,cached);self.assertLess(abs(plan['clock']['audioSamples']/48000-plan['clock']['seconds']),1/48000)
            changed=dict(plan);changed['cropPercent']=99;(folder/'plan.json').write_text(json.dumps(changed))
            restored,_=adaptive.prepare(source,info,settings,DEEP,root,lambda:False,lambda _:None)
            self.assertEqual(restored,plan)
            source.write_bytes(source.read_bytes()+b'changed')
            second,_=adaptive.prepare(source,info,settings,DEEP,root,lambda:False,lambda _:None)
            self.assertNotEqual(second['key'],plan['key'])

    def test_real_segmented_render_rate_sync_and_resume(self):
        with tempfile.TemporaryDirectory(prefix='dedup 中文 ') as d:
            root=Path(d);source=self.fixture(root);settings=dataclasses.replace(PRESETS[DEEP],dedup_strategy='adaptive',auto_quality=False,encoder_mode='cpu',encoder_preset='fast')
            output=process_video(source,root/'out',DEEP,settings,filename='成片.mp4');info=probe(output);validate_av_timeline(info)
            report=json.loads(output.with_suffix('.dedup-report.json').read_text())
            self.assertGreaterEqual(info['bit_rate'],4_000_000);self.assertEqual(info['frame_count'],report['clock']['frames'])
            self.assertEqual(len(report['diagnostics']['samples']),3)
            stamp=output.stat().st_mtime_ns
            with patch('app.dedup.encoding.encode',side_effect=AssertionError('must resume verified output')):
                self.assertEqual(process_video(source,root/'out',DEEP,settings,filename='成片.mp4'),output)
            self.assertEqual(output.stat().st_mtime_ns,stamp)
            self.assertFalse(list((root/'out').glob('*.filter')))

    def test_silent_2997fps_preserved_and_fixed_mode_still_available(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=self.fixture(root,3,'30000/1001',False)
            settings=dataclasses.replace(PRESETS[SMART],dedup_strategy='adaptive',auto_quality=False,encoder_mode='cpu',encoder_preset='fast')
            target=process_video(source,root/'adaptive',SMART,settings);metadata=probe(target)
            self.assertFalse(metadata['has_audio']);self.assertEqual(metadata['frame_rate'],'30000/1001')
            legacy=process_video(source,root/'fixed',SMART,dataclasses.replace(settings,dedup_strategy='fixed'))
            self.assertTrue(legacy.is_file());self.assertFalse(legacy.with_suffix('.dedup-report.json').exists())

    def test_quality_failure_and_cancellation_leave_previous_output(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=self.fixture(root,2);out=root/'out';out.mkdir();target=out/'prior.mp4';target.write_bytes(b'previous')
            settings=dataclasses.replace(PRESETS[SMART],dedup_strategy='adaptive',auto_quality=False,encoder_mode='cpu')
            with patch.object(adaptive,'assess',return_value={'qualityFailures':['fixture damage']}):
                with self.assertRaisesRegex(RuntimeError,'画质校验'):process_video(source,out,SMART,settings,filename=target.name)
            self.assertEqual(target.read_bytes(),b'previous')
            with self.assertRaises(ProcessingCancelled):process_video(source,out,SMART,settings,lambda:True,filename=target.name)
            self.assertEqual(target.read_bytes(),b'previous')

    def test_picture_validation_detects_obvious_black_damage(self):
        original=np.full((80,80,3),128,np.uint8);original[::4]=200
        with patch.object(adaptive,'frame',side_effect=[original,np.zeros_like(original)]*3):
            result=adaptive.assess('source','out',dict(trimHead=0,duration=10,speed=1,clock=dict(seconds=10)),lambda:False,lambda _:None)
        self.assertTrue(result['qualityFailures'])

    def test_flash_audio_alignment_remains_stable_across_visual_segments(self):
        ff=executable('ffmpeg')
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'pulses.mp4'
            subprocess.run([ff,'-v','error','-y','-f','lavfi','-i',"color=black:s=96x64:r=30:d=32,drawbox=color=white:t=fill:enable='lt(mod(t,4),0.15)'",'-f','lavfi','-i',r'aevalsrc=if(lt(mod(t\,4)\,0.15)\,0.8*sin(2*PI*1000*t)\,0):s=48000:d=32','-c:v','libx264','-bf','0','-c:a','aac',str(source)],capture_output=True,check=True)
            settings=dataclasses.replace(PRESETS[DEEP],dedup_strategy='adaptive',auto_quality=False,encoder_mode='cpu',sharpen=0,encoder_preset='fast')
            target=process_video(source,root/'out',DEEP,settings)
            v=np.frombuffer(subprocess.check_output([ff,'-v','error','-i',str(target),'-an','-vf','scale=1:1','-f','rawvideo','-pix_fmt','gray','pipe:1']),np.uint8)>150
            starts=np.where(v & ~np.r_[False,v[:-1]])[0]/30
            audio=np.frombuffer(subprocess.check_output([ff,'-v','error','-i',str(target),'-vn','-ac','1','-ar','48000','-f','f32le','pipe:1']),np.float32)
            n=len(audio)//240;active=np.sqrt((audio[:n*240].reshape(-1,240)**2).mean(axis=1))>.12
            pulses=np.where(active & ~np.r_[False,active[:-1]])[0]*.005
            self.assertEqual(len(starts),8);self.assertEqual(len(pulses),8)
            self.assertLess(float(np.max(abs(starts-pulses))),.045)


    def test_failed_publication_keeps_previous_video_and_receipt(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=self.fixture(root,2);out=root/'out';out.mkdir();target=out/'existing.mp4';target.write_bytes(b'previous video')
            receipt=target.with_suffix('.dedup-report.json');receipt.write_text('previous report')
            settings=dataclasses.replace(PRESETS[DEEP],dedup_strategy='adaptive',auto_quality=False,encoder_mode='cpu')
            replace=os.replace
            def publish(first,second):
                if Path(second)==target:raise OSError('fixture publish failure')
                return replace(first,second)
            with patch('app.dedup.processor.os.replace',side_effect=publish):
                with self.assertRaisesRegex(OSError,'publish failure'):process_video(source,out,DEEP,settings,filename=target.name)
            self.assertEqual(target.read_bytes(),b'previous video');self.assertEqual(receipt.read_text(),'previous report')
            self.assertFalse(list(out.rglob('result.json')))


    def test_trimmed_aac_flash_alignment_is_not_cumulatively_shifted(self):
        ff=executable('ffmpeg')
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'aac-2997.mp4'
            subprocess.run([ff,'-v','error','-y','-f','lavfi','-i',"color=black:s=96x64:r=30000/1001:d=32,drawbox=color=white:t=fill:enable='lt(mod(t,4),0.15)'",'-f','lavfi','-i',r'aevalsrc=if(lt(mod(t\,4)\,0.15)\,0.8*sin(2*PI*1000*t)\,0):s=48000:d=32','-c:v','libx264','-bf','0','-c:a','aac',str(source)],capture_output=True,check=True)
            for head in (1.013,3.7):
                with self.subTest(head=head):
                    settings=dataclasses.replace(PRESETS[DEEP],dedup_strategy='adaptive',trim_head=head,auto_quality=False,encoder_mode='cpu',sharpen=0,encoder_preset='fast')
                    target=process_video(source,root/str(head),DEEP,settings)
                    rate=30000/1001
                    v=np.frombuffer(subprocess.check_output([ff,'-v','error','-i',str(target),'-an','-vf','scale=1:1','-f','rawvideo','-pix_fmt','gray','pipe:1']),np.uint8)>150
                    starts=np.where(v & ~np.r_[False,v[:-1]])[0]/rate
                    audio=np.frombuffer(subprocess.check_output([ff,'-v','error','-i',str(target),'-vn','-ac','1','-ar','48000','-f','f32le','pipe:1']),np.float32)
                    n=len(audio)//240;active=np.sqrt((audio[:n*240].reshape(-1,240)**2).mean(axis=1))>.12
                    pulses=np.where(active & ~np.r_[False,active[:-1]])[0]*.005
                    self.assertEqual(len(starts),7);self.assertEqual(len(pulses),7)
                    self.assertLess(float(np.max(abs(starts-pulses))),.045)


    def test_non_square_pixel_display_aspect_is_preserved(self):
        ff=executable('ffmpeg')
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'anamorphic.mp4'
            subprocess.run([ff,'-v','error','-y','-f','lavfi','-i','testsrc2=s=160x96:r=25:d=2','-vf','setsar=4/3','-c:v','libx264',str(source)],check=True,capture_output=True)
            settings=dataclasses.replace(PRESETS[SMART],dedup_strategy='adaptive',auto_quality=False,encoder_mode='cpu')
            target=process_video(source,root/'out',SMART,settings)
            self.assertEqual(probe(target)['sample_aspect_ratio'],probe(source)['sample_aspect_ratio'])

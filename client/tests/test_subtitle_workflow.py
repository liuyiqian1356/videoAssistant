import dataclasses
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from app import subtitle_workflow as flow, subtitle_workbench as sub
from app.storyboard.models import TranscriptSegment
from app.media_tools import executable
from app.process_utils import hidden_process_options


class FakeChat:
    route_info=dict(source='personal',provider='deepseek',model='test',host='example.test')
    def __init__(self):self.calls=0
    def complete(self,*args):
        self.calls+=1
        return json.dumps(dict(cues=[dict(id=1,text='请把3份资料给我。')]),ensure_ascii=False)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.source=self.root/'测试源.mp4'
        subprocess.run([executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i','color=c=navy:s=320x240:r=25:d=2','-f','lavfi','-i','sine=duration=2','-c:v','libx264',*sub.quality_args(6),'-c:a','aac','-shortest',str(self.source)],check=True,capture_output=True,**hidden_process_options())
        self.rows=[TranscriptSegment(.1,1.8,'给我3份资料。')]

    def test_prepare_and_render_resume_without_retranscribing_or_erasing(self):
        import shutil
        def erase(source,target,*args):shutil.copyfile(source,target)
        before=self.source.read_bytes()
        with patch('app.storyboard.transcript.transcribe',return_value=self.rows) as transcript,patch('app.subtitle_erase.engine.erase_video',side_effect=erase) as erase_call:
            prepared=flow.prepare(self.source,erase=True)
            again=flow.prepare(self.source,erase=True)
            self.assertEqual(prepared,again);self.assertEqual(transcript.call_count,1);self.assertEqual(erase_call.call_count,1)
            Path(prepared['renderSource']).write_bytes(b'changed')
            flow.prepare(self.source,erase=True)
            self.assertEqual(transcript.call_count,1);self.assertEqual(erase_call.call_count,2)
        target=self.root/'完成.mp4';cues=[sub.Cue(**r) for r in prepared['cues']]
        flow.burn_prepared(prepared,target,cues,sub.Style())
        with patch.object(sub,'burn',side_effect=AssertionError('must reuse completed render')):
            flow.burn_prepared(prepared,target,cues,sub.Style())
        self.assertEqual(self.source.read_bytes(),before)
        self.assertGreaterEqual(sub.probe(target)['bit_rate'],4_000_000)

    def test_failed_erase_retains_transcript_and_previous_clean_video(self):
        import shutil
        def erase(source,target,*args):shutil.copyfile(source,target)
        with patch('app.storyboard.transcript.transcribe',return_value=self.rows),patch('app.subtitle_erase.engine.erase_video',side_effect=erase):
            prepared=flow.prepare(self.source,erase=True)
        before=Path(prepared['renderSource']).read_bytes()
        changed=dataclasses.replace(flow.VideoSettings(),subtitle_top=50)
        with patch('app.storyboard.transcript.transcribe',side_effect=AssertionError('no repeated ASR')),patch('app.subtitle_erase.engine.erase_video',side_effect=RuntimeError('erase failure')):
            with self.assertRaisesRegex(RuntimeError,'erase failure'):flow.prepare(self.source,erase=True,settings=changed)
        data=json.loads((flow.workspace(self.source)/'workflow.json').read_text(encoding='utf-8'))
        self.assertEqual(data['failure']['stage'],'erase');self.assertEqual(Path(prepared['renderSource']).read_bytes(),before)
        self.assertEqual(data['steps']['transcript']['status'],'complete')

    def test_changed_original_refuses_prepared_render_and_cancel_does_not_modify_source(self):
        with patch('app.storyboard.transcript.transcribe',return_value=self.rows):prepared=flow.prepare(self.source)
        self.source.write_bytes(self.source.read_bytes()+b'extra')
        with self.assertRaisesRegex(ValueError,'源视频内容'):flow.burn_prepared(prepared,self.root/'out.mp4',[sub.Cue(**r) for r in prepared['cues']],sub.Style())
        before=self.source.read_bytes()
        with self.assertRaises(flow.ProcessingCancelled):flow.prepare(self.source,stop=lambda:True)
        self.assertEqual(self.source.read_bytes(),before)

    def test_rewrite_draft_keeps_timing_original_and_cached_request(self):
        client=FakeChat();cues=[sub.Cue(.1,1.8,self.rows[0].text)];before=dataclasses.asdict(cues[0])
        result=flow.rewrite_draft(cues,client=client,cache_dir=self.root/'draft')
        self.assertTrue(result['requiresApproval']);self.assertEqual(result['cues'][0]['start'],.1);self.assertEqual(dataclasses.asdict(cues[0]),before)
        again=flow.rewrite_draft(cues,client=client,cache_dir=self.root/'draft')
        self.assertEqual(result,again);self.assertEqual(client.calls,1)

    def test_invalid_rewrite_retries_three_times_and_never_applies(self):
        client=FakeChat();original=client.complete
        def invalid(*args):
            client.calls+=1
            return '{"cues":[{"id":1,"text":"请给我30份资料。"}]}'
        client.complete=invalid;cues=[sub.Cue(0,1,'给我3份资料。')]
        from app.ai_storyboard.retry import run_model_task
        def fast(action,**kwargs):return run_model_task(action,wait=lambda *_:True,**kwargs)
        with patch('app.ai_storyboard.retry.run_model_task',side_effect=fast):
            with self.assertRaisesRegex(Exception,'改变了原数字'):flow.rewrite_draft(cues,client=client)
        self.assertEqual(client.calls,4);self.assertEqual(cues[0].text,'给我3份资料。')

    def test_process_lease_blocks_same_source_recovers_dead_owner_and_keeps_other_sources_separate(self):
        import os,psutil
        with flow._workflow_lease(self.source):
            with self.assertRaisesRegex(ValueError,'其他窗口或进程'):
                with flow._workflow_lease(self.source):pass
            other=self.root/'other.mp4';other.write_bytes(b'other')
            with flow._workflow_lease(other):pass
        lock=flow.workspace(self.source)/'.workflow.lock'
        lock.write_text(json.dumps(dict(pid=os.getpid(),created=psutil.Process().create_time()-1000,nonce='stale')),encoding='utf-8')
        with flow._workflow_lease(self.source):self.assertTrue(lock.is_file())
        self.assertFalse(lock.exists())

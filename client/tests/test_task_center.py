import dataclasses
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app import task_center, works
from app.delivery_repair import Journal


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.src=self.root/'source';self.src.mkdir();(self.src/'第1集.mp4').write_bytes(b'source')
        self.registry=task_center.Registry(self.root/'tasks.db')
        self.req=works.WorkRequest(self.src,self.root/'out','测试',generated_synopsis='简介',mode=works.MODE_NORMAL,deliver_report=False,deliver_engineering=False,deliver_storyboard=False)

    def test_durable_history_exclusion_and_dead_owner(self):
        first=self.registry.enqueue(self.req);second=self.registry.enqueue(self.req)
        self.registry.claim(first,'new')
        with self.assertRaisesRegex(ValueError,'已有任务'):self.registry.claim(second,'new')
        self.registry.event(first,'main','已完成 api_key=secret-token sk-thisisasecret')
        other=task_center.Registry(self.registry.path,alive=lambda *_:False);other.recover()
        self.assertEqual(other.get(first)['status'],'interrupted')
        self.assertNotIn('secret-token',other.logs(first)[0]['message'])
        other.claim(second,'new');other.cancel(second)
        self.assertTrue(other.cancelled(second));self.assertEqual(other.get(second)['status'],'stopping')
        other.finish(second,'stopped');other.claim(first,'resume')
        with other.db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM attempts WHERE task=?',(first,)).fetchone()[0],2)

    def test_changed_input_refuses_resume(self):
        task=self.registry.enqueue(self.req);(self.src/'第1集.mp4').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'输入视频已'):task_center.execute(task,registry=self.registry,kind='resume')
        self.assertEqual(self.registry.get(task)['status'],'queued')

    def test_resume_reuses_valid_video_and_rebuilds_corrupt_video(self):
        task=self.registry.enqueue(self.req);out=self.req.output_dir/self.req.title
        def process(*args,**kw):
            path=out/kw['filename'];path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'validated-output');return path
        with patch.object(works,'executable',return_value='ffmpeg'),patch.object(works,'process_video',side_effect=process) as encode:
            task_center.execute(task,registry=self.registry)
            task_center.execute(task,registry=self.registry,kind='resume')
            self.assertEqual(encode.call_count,1)
            (out/'测试 - 第1集.mp4').write_bytes(b'corrupt')
            task_center.execute(task,registry=self.registry,kind='resume')
            self.assertEqual(encode.call_count,2)
        self.assertEqual(self.registry.get(task)['status'],'complete')
        self.assertTrue(self.registry.get(task)['journal'])

    def test_typed_checkpoint_requires_all_files(self):
        journal=Journal(self.root/'j.json',self.req)
        a=self.root/'a';a.write_text('a');b=self.root/'b';b.write_text('b')
        journal.call('x','x','步骤',lambda:[a,b])
        journal=Journal(journal.path,resume=True)
        self.assertEqual(journal.call('x','x','步骤',lambda:self.fail('no rerun')),[a.resolve(),b.resolve()])
        b.unlink();self.assertFalse(journal.reusable('x'))
        journal.call('x','x','步骤',lambda:None,outputs=[a,b]);self.assertFalse(journal.reusable('x'))

    def test_import_old_journal_is_idempotent_and_never_full_resumes(self):
        path=self.root/'history'/'.delivery-state.json';j=Journal(path,self.req);j.record('poster','poster','海报',error='fixture')
        self.assertEqual(self.registry.import_folder(path.parent),(1,[]));self.assertEqual(self.registry.import_folder(path.parent),(0,[]))
        task=self.registry.list()[0]['id']
        with self.assertRaisesRegex(ValueError,'仅支持修复'):task_center.execute(task,registry=self.registry,kind='resume')

    def test_pending_failure_keeps_partial_status(self):
        def pipeline(req,log,stop,**kwargs):
            j=Journal(self.root/'output'/'.delivery-state.json',req);j.record('poster','poster','海报',error='failed')
            kwargs['on_journal'](j.path);return 1,0
        with patch.object(works,'run_work',side_effect=pipeline):
            task_center.run_work(self.req,lambda *_:None,registry=self.registry)
        self.assertEqual(self.registry.list()[0]['status'],'partial')

    def test_resume_only_retries_changed_poster_and_preserves_script(self):
        req=dataclasses.replace(self.req,deliver_poster=True,deliver_storyboard=True)
        task=self.registry.enqueue(req);out=req.output_dir/req.title
        def script(*args,**kwargs):
            path=out/'脚本.md';path.write_text('script',encoding='utf-8');return path
        def poster(*args,**kwargs):(out/'海报.jpg').write_bytes(b'poster')
        def process(*args,**kwargs):
            path=out/kwargs['filename'];path.write_bytes(b'video');return path
        with patch.object(works,'executable',return_value='ffmpeg'),patch.object(works,'process_video',side_effect=process),patch.object(works,'_deliver_ai_storyboard',side_effect=script) as script_call,patch.object(works.package_assets,'export_poster',side_effect=poster) as poster_call:
            task_center.execute(task,registry=self.registry)
            task_center.execute(task,registry=self.registry,kind='resume')
            self.assertEqual(script_call.call_count,1);self.assertEqual(poster_call.call_count,1)
            (out/'海报.jpg').write_bytes(b'changed')
            task_center.execute(task,registry=self.registry,kind='resume')
            self.assertEqual(script_call.call_count,1);self.assertEqual(poster_call.call_count,2)
            self.assertTrue(poster_call.call_args.kwargs['force'])

    def test_resumed_merge_skips_overlap_analysis_for_verified_mother(self):
        from app.video_merge import prepare_full_series
        (self.src/'第2集.mp4').write_bytes(b'episode2')
        path=self.root/'merged.mp4';path.write_bytes(b'known-good')
        journal=Journal(self.root/'j.json',self.req)
        journal.record('merge:full-series','merge','母片',target=path,outputs=[path])
        resumed=Journal(journal.path,resume=True)
        with patch('app.video_merge.detect_repeated_tail',side_effect=AssertionError('no repeated analysis')):
            result=prepare_full_series(works.list_videos(self.src),self.root,resumed,lambda *_:None)
        self.assertEqual(result,[path.resolve()])

import dataclasses
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from app import batch_queue,task_center,works


class BatchQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.db=task_center.Registry(self.root/'tasks.db');self.requests=[]
        for i in range(3):
            src=self.root/f'作品{i}';src.mkdir();(src/'第一集.mp4').write_bytes(b'video')
            self.requests.append(works.WorkRequest(src,self.root/'out',src.name,mode=works.MODE_NORMAL,generated_synopsis='简介',deliver_storyboard=False))
    def test_entire_batch_is_saved_before_execution_and_survives_restart(self):
        batch=batch_queue.enqueue(self.requests,registry=self.db)
        rows=batch_queue.get(batch,registry=self.db)['tasks'];self.assertEqual([r['batch_order'] for r in rows],[1,2,3])
        self.assertTrue(all(r['status']=='queued' for r in rows))
        self.db.finish(rows[0]['id'],'complete',ok=1)
        self.db=task_center.Registry(self.db.path)
        called=[]
        with patch.object(works,'run_work',side_effect=lambda req,*a,**kw:(called.append(req.title) or (1,0))):
            batch_queue.run(batch,registry=self.db)
        self.assertEqual(called,['作品1','作品2'])
        self.assertEqual(batch_queue.get(batch,registry=self.db)['status'],'complete')
    def test_bad_input_does_not_abort_other_works(self):
        batch=batch_queue.enqueue(self.requests,registry=self.db)
        (self.requests[1].input_dir/'第一集.mp4').write_bytes(b'changed')
        called=[];messages=[]
        with patch.object(works,'run_work',side_effect=lambda req,*a,**kw:(called.append(req.title) or (1,0))):
            batch_queue.run(batch,lambda *args:messages.append(args),registry=self.db)
        self.assertEqual(called,['作品0','作品2'])
        data=batch_queue.get(batch,registry=self.db)
        self.assertEqual([r['status'] for r in data['tasks']],['complete','failed','complete'])
        self.assertEqual(data['status'],'partial');self.assertTrue(any('输入视频已' in m[2] for m in messages))
    def test_cancel_preserves_unstarted_tasks_and_can_resume(self):
        batch=batch_queue.enqueue(self.requests,registry=self.db)
        def first(req,*args,**kwargs):
            batch_queue.cancel(batch,registry=self.db);return 0,0
        with patch.object(works,'run_work',side_effect=first):batch_queue.run(batch,registry=self.db)
        data=batch_queue.get(batch,registry=self.db)
        self.assertEqual(data['status'],'stopped');self.assertEqual(data['tasks'][1]['status'],'queued')
        with patch.object(works,'run_work',return_value=(1,0)) as run:batch_queue.run(batch,registry=self.db)
        self.assertEqual(run.call_count,3);self.assertEqual(batch_queue.get(batch,registry=self.db)['status'],'complete')
    def test_concurrent_queue_and_manual_task_are_excluded(self):
        batch=batch_queue.enqueue(self.requests,registry=self.db);entered=threading.Event();release=threading.Event();errors=[]
        def pipeline(*args,**kwargs):entered.set();release.wait(4);return 1,0
        def run():
            try:batch_queue.run(batch,registry=self.db)
            except Exception as e:errors.append(e)
        with patch.object(works,'run_work',side_effect=pipeline):
            worker=threading.Thread(target=run);worker.start()
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaisesRegex(ValueError,'整批队列正在'):batch_queue.run(batch,registry=self.db)
                queued=batch_queue.get(batch,registry=self.db)['tasks'][1]['id']
                with self.assertRaisesRegex(ValueError,'属于正在执行'):task_center.execute(queued,registry=self.db)
            finally:release.set();worker.join(5)
        self.assertFalse(worker.is_alive());self.assertEqual(errors,[])
    def test_dead_batch_owner_releases_for_explicit_resume_only(self):
        batch=batch_queue.enqueue(self.requests,registry=self.db)
        with self.db.db() as db:db.execute("UPDATE batches SET status='running',owner_pid=99999999,owner_start=0,lease_token='old' WHERE id=?",(batch,))
        data=batch_queue.get(batch,registry=self.db)
        self.assertEqual(data['status'],'interrupted');self.assertTrue(all(t['status']=='queued' for t in data['tasks']))
    def test_enqueue_is_atomic_and_rejects_duplicate_sources(self):
        with self.assertRaisesRegex(ValueError,'重复'):batch_queue.enqueue([self.requests[0],self.requests[0]],registry=self.db)
        self.assertEqual(self.db.list(),[])
        with self.db.db() as db:self.assertEqual(db.execute('SELECT count(*) FROM batches').fetchone()[0],0)
    def test_migration_preserves_existing_task(self):
        task=self.db.enqueue(self.requests[0])
        with self.db.db() as db:
            db.execute('DROP INDEX task_batch');db.execute('ALTER TABLE tasks DROP COLUMN batch_id');db.execute('ALTER TABLE tasks DROP COLUMN batch_order');db.execute('DROP TABLE batches')
        upgraded=task_center.Registry(self.db.path)
        self.assertEqual(upgraded.get(task)['title'],'作品0');self.assertIsNone(upgraded.get(task)['batch_id'])

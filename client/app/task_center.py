"""Durable work history and exclusive resumable execution. No Tk calls here."""
from __future__ import annotations
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid
import psutil
from .delivery_repair import Journal,_json_value
from .proof_package import clean

ACTIVE=('running','stopping')
STATES={'queued':'待处理','running':'处理中','stopping':'正在停止','interrupted':'已中断','stopped':'已停止','complete':'已完成','partial':'待修复','failed':'失败','imported':'历史导入'}


def _database():
    from .dedup.settings_store import _path
    return _path().parent/'tasks.sqlite3'


def _alive(pid,started):
    if not pid:return False
    try:
        process=psutil.Process(pid)
        return abs(process.create_time()-started)<.1 and process.is_running() and process.status() not in (psutil.STATUS_ZOMBIE,psutil.STATUS_DEAD)
    except psutil.NoSuchProcess:return False
    except psutil.AccessDenied:return True


def input_snapshot(folder):
    from .works import list_videos
    return [dict(path=str(p.resolve()),bytes=p.stat().st_size,mtime=p.stat().st_mtime_ns) for p in list_videos(Path(folder))]


def request_from_data(data):
    from .works import WorkRequest
    from .dedup.processor import VideoSettings
    data=dict(data)
    for key in ('input_dir','output_dir','cost_template_path'):
        if data.get(key):data[key]=Path(data[key])
    if isinstance(data.get('video_settings'),dict):data['video_settings']=VideoSettings(**data['video_settings'])
    return WorkRequest(**data)


class Registry:
    def __init__(self,path=None,alive=_alive):
        self.path=Path(path or _database());self.path.parent.mkdir(parents=True,exist_ok=True);self.alive=alive
        with self.db() as db:
            db.executescript('''PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS tasks(
              id TEXT PRIMARY KEY,title TEXT,source TEXT,output TEXT,status TEXT,stage TEXT,percent REAL,
              updated REAL,started REAL,finished REAL,journal TEXT,request TEXT,inputs TEXT,
              owner_pid INTEGER,owner_start REAL,attempt INTEGER DEFAULT 0,ok INTEGER DEFAULT 0,
              failed INTEGER DEFAULT 0,cancel INTEGER DEFAULT 0,imported INTEGER DEFAULT 0);
            CREATE INDEX IF NOT EXISTS task_updated ON tasks(updated DESC);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,task TEXT,at REAL,channel TEXT,message TEXT);
            CREATE INDEX IF NOT EXISTS event_task ON events(task,id);
            CREATE TABLE IF NOT EXISTS reservations(resource TEXT PRIMARY KEY,task TEXT);
            CREATE TABLE IF NOT EXISTS attempts(task TEXT,number INTEGER,started REAL,finished REAL,status TEXT,kind TEXT,PRIMARY KEY(task,number));''')
            from .batch_queue import migrate
            migrate(db)
        if os.name!='nt':self.path.chmod(0o600)
    @contextlib.contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=5);db.row_factory=sqlite3.Row
        try:
            yield db;db.commit()
        except BaseException:db.rollback();raise
        finally:db.close()
    def enqueue(self,req,*,journal='',imported=False):
        rows=input_snapshot(req.input_dir);task=uuid.uuid4().hex;now=time.time()
        with self.db() as db:
            db.execute('INSERT INTO tasks(id,title,source,output,status,stage,updated,journal,request,inputs,imported) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (task,req.title,str(req.input_dir.resolve()),str(req.output_dir.resolve()),'imported' if imported else 'queued','历史记录，仅修复已记录步骤' if imported else '等待开始',now,str(journal),json.dumps(_json_value(req),ensure_ascii=False),json.dumps(rows,ensure_ascii=False),int(imported)))
        return task
    def recover(self):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            rows=db.execute("SELECT id,owner_pid,owner_start,attempt FROM tasks WHERE status IN ('running','stopping')").fetchall()
            for row in rows:
                if not self.alive(row['owner_pid'],row['owner_start']):
                    db.execute("UPDATE tasks SET status='interrupted',stage='程序已退出，可继续未完成内容',updated=?,owner_pid=NULL WHERE id=?",(time.time(),row['id']))
                    db.execute('DELETE FROM reservations WHERE task=?',(row['id'],))
                    db.execute("UPDATE attempts SET status='interrupted',finished=? WHERE task=? AND number=?",(time.time(),row['id'],row['attempt']))
            for batch in db.execute("SELECT * FROM batches WHERE status IN ('running','stopping')").fetchall():
                if not self.alive(batch['owner_pid'],batch['owner_start']):
                    db.execute("UPDATE batches SET status='interrupted',owner_pid=NULL,lease_token=NULL,updated=? WHERE id=?",(time.time(),batch['id']))
    def list(self,search='',status=''):
        self.recover()
        with self.db() as db:
            return [dict(r) for r in db.execute('SELECT id,title,source,output,status,stage,percent,updated,started,finished,journal,attempt,ok,failed,imported,batch_id,batch_order FROM tasks WHERE (title LIKE ? OR source LIKE ?) AND (? = ? OR status=?) ORDER BY updated DESC LIMIT 500',('%'+search+'%','%'+search+'%',status,'',status))]
    def get(self,task):
        with self.db() as db:row=db.execute('SELECT * FROM tasks WHERE id=?',(task,)).fetchone()
        if row is None:raise ValueError('任务不存在')
        data=dict(row);data['request']=json.loads(data['request']);data['inputs']=json.loads(data['inputs']);return data
    def claim(self,task,kind,*,batch_token=None):
        self.recover();owner=psutil.Process(os.getpid()).create_time()
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE');row=db.execute('SELECT * FROM tasks WHERE id=?',(task,)).fetchone()
            if row is None:raise ValueError('任务不存在')
            if row['batch_id']:
                batch=db.execute('SELECT * FROM batches WHERE id=?',(row['batch_id'],)).fetchone()
                if batch and batch['status'] in ACTIVE and batch['lease_token']!=batch_token:
                    raise ValueError('作品属于正在执行的整批队列，请先停止整批队列')
            if row['status'] in ACTIVE:raise ValueError('该任务正在另一个窗口或进程中处理')
            for resource in ('source:'+os.path.normcase(row['source']),'output:'+os.path.normcase(row['output'])):
                occupied=db.execute('SELECT task FROM reservations WHERE resource=?',(resource,)).fetchone()
                if occupied and occupied[0]!=task:raise ValueError('同一输入或输出目录已有任务运行，请等待或停止该任务')
                db.execute('INSERT OR REPLACE INTO reservations VALUES(?,?)',(resource,task))
            number=row['attempt']+1;now=time.time()
            db.execute("UPDATE tasks SET status='running',stage=?,percent=NULL,updated=?,started=?,finished=NULL,owner_pid=?,owner_start=?,attempt=?,cancel=0 WHERE id=?",('继续处理' if kind=='resume' else '修复失败步骤' if kind=='repair' else '指定集数独立重跑' if kind=='episode' else '准备处理',now,now,os.getpid(),owner,number,task))
            db.execute('INSERT INTO attempts VALUES(?,?,?,?,?,?)',(task,number,now,None,'running',kind))
    def event(self,task,channel,message):
        message=str(clean(str(message)))[:12000]
        with self.db() as db:
            db.execute('INSERT INTO events(task,at,channel,message) VALUES(?,?,?,?)',(task,time.time(),channel,message))
            last=db.execute('SELECT last_insert_rowid()').fetchone()[0]
            if last%100==0:db.execute('DELETE FROM events WHERE task=? AND id NOT IN (SELECT id FROM events WHERE task=? ORDER BY id DESC LIMIT 10000)',(task,task))
    def logs(self,task,limit=500):
        with self.db() as db:return [dict(r) for r in db.execute('SELECT id,at,channel,message FROM events WHERE task=? ORDER BY id DESC LIMIT ?',(task,limit))][::-1]
    def progress(self,task,stage,percent):
        percent=None if percent is None else min(100,max(0,float(percent)))
        with self.db() as db:db.execute('UPDATE tasks SET stage=?,percent=?,updated=? WHERE id=?',(str(stage)[:500],percent,time.time(),task))
    def journal(self,task,path):
        journal=Journal(path);req=journal.data['request']
        with self.db() as db:db.execute('UPDATE tasks SET journal=?,title=?,request=?,updated=? WHERE id=?',(str(journal.path.resolve()),req['title'],json.dumps(req,ensure_ascii=False),time.time(),task))
    def cancel(self,task):
        with self.db() as db:db.execute("UPDATE tasks SET cancel=1,status=CASE WHEN status='running' THEN 'stopping' ELSE status END,stage='正在停止，等待当前操作退出' WHERE id=? AND status IN ('running','stopping')",(task,))
    def cancelled(self,task):
        with self.db() as db:return bool(db.execute('SELECT cancel FROM tasks WHERE id=?',(task,)).fetchone()[0])
    def finish(self,task,status,ok=0,failed=0):
        with self.db() as db:
            now=time.time();db.execute('UPDATE tasks SET status=?,stage=?,percent=?,ok=?,failed=?,finished=?,updated=?,owner_pid=NULL WHERE id=?',(status,STATES[status],100 if status=='complete' else None,ok,failed,now,now,task))
            db.execute('DELETE FROM reservations WHERE task=?',(task,))
            db.execute('UPDATE attempts SET status=?,finished=? WHERE task=? AND number=(SELECT attempt FROM tasks WHERE id=?)',(status,now,task,task))
    def import_folder(self,folder):
        folder=Path(folder);paths=[folder/'.delivery-state.json',*folder.glob('*/.delivery-state.json')];added=0;errors=[]
        if len(paths)>2000:raise ValueError('一次最多导入2000个作品，请选择更小的目录')
        for path in paths:
            if not path.is_file():continue
            try:
                journal=Journal(path)
                with self.db() as db:known=db.execute('SELECT id FROM tasks WHERE journal=?',(str(journal.path.resolve()),)).fetchone()
                if known:continue
                self.enqueue(request_from_data(journal.data['request']),journal=journal.path.resolve(),imported=True);added+=1
            except Exception as error:errors.append(path.parent.name+'：'+str(error))
        return added,errors


_default=None
_default_lock=threading.Lock()
def default_registry():
    global _default
    with _default_lock:
        if _default is None:_default=Registry()
    return _default


def run_work(req,log,should_stop=lambda:False,*,progress=lambda *_:None,on_journal=lambda _:None,registry=None,on_task=lambda _:None):
    registry=registry or default_registry();task=registry.enqueue(req);on_task(task)
    return execute(task,log,should_stop,progress=progress,on_journal=on_journal,registry=registry)


def execute(task,log=lambda *_:None,should_stop=lambda:False,*,progress=lambda *_:None,on_journal=lambda _:None,registry=None,kind='new',episode=None,episode_options=None,batch_token=None):
    from . import works
    from .delivery_repair import repair_pending
    from .dedup.processor import ProcessingCancelled
    registry=registry or default_registry();data=registry.get(task)
    if kind in ('resume','episode') and data['imported']:raise ValueError('历史导入缺少原始输入快照，仅支持修复已记录的失败步骤')
    if not data['imported'] and input_snapshot(Path(data['source']))!=data['inputs']:
        raise ValueError('输入视频已增加、删除或变化，不能混用原任务。请恢复原文件，或新建任务重新处理')
    registry.claim(task,kind,batch_token=batch_token);heartbeat_stop=threading.Event()
    def heartbeat():
        while not heartbeat_stop.wait(5):
            try:
                with registry.db() as db:db.execute('UPDATE tasks SET updated=? WHERE id=?',(time.time(),task))
            except sqlite3.Error:pass
    thread=threading.Thread(target=heartbeat,daemon=True);thread.start();last_check=[0,False]
    def stopped():
        if should_stop():return True
        if time.monotonic()-last_check[0]>.4:last_check[:]=[time.monotonic(),registry.cancelled(task)]
        return last_check[1]
    def emit(channel,message):registry.event(task,channel,message);log(channel,message)
    def report(stage,percent):registry.progress(task,stage,percent);progress(stage,percent)
    def journal_ready(path):registry.journal(task,path);on_journal(path)
    try:
        req=request_from_data(data['request'])
        if kind=='episode':
            if not data['journal']:raise ValueError('尚无逐集处理记录，请先完成作品处理')
            from .episode_rerun import start_episode
            ok,failed=start_episode(Journal(data['journal']),episode,episode_options or {},emit,stopped,report)
        elif kind=='repair':
            if not data['journal']:raise ValueError('任务尚未生成交付记录，请使用继续未完成内容')
            pending=repair_pending(Path(data['journal']),emit,stopped,report)
            ok,failed=0,pending
        else:
            if data['journal']:
                current=Journal(data['journal']);req=request_from_data(current.data['request'])
            ok,failed=works.run_work(req,emit,stopped,progress=report,on_journal=journal_ready,resume=kind=='resume')
        current=registry.get(task)
        if current['journal'] and Path(current['journal']).is_file():
            registry.journal(task,current['journal'])
            pending=len(Journal(current['journal']).failures)
        else:pending=0
        state='stopped' if stopped() else 'partial' if failed or pending else 'complete'
        if data['imported'] and state=='complete':state='imported'
        registry.finish(task,state,ok,failed);return ok,failed
    except ProcessingCancelled:
        registry.finish(task,'stopped');return 0,0
    except BaseException as error:
        emit('main',f'任务未完成 — {type(error).__name__}：{error}')
        registry.finish(task,'failed',failed=1);raise
    finally:heartbeat_stop.set();thread.join(timeout=.2)


def repair_work(path, log, should_stop=lambda:False, progress=lambda *_:None, *, registry=None):
    registry=registry or default_registry()
    journal=Journal(path)
    with registry.db() as db:
        row=db.execute('SELECT id FROM tasks WHERE journal=? ORDER BY updated DESC LIMIT 1',(str(journal.path.resolve()),)).fetchone()
    task=row[0] if row else registry.enqueue(request_from_data(journal.data['request']),journal=journal.path.resolve(),imported=True)
    return execute(task,log,should_stop,progress=progress,registry=registry,kind='repair')

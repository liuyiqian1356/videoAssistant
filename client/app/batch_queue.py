"""Durable ordered batches. Restart recovery is explicit and never starts AI calls."""
from __future__ import annotations

import dataclasses
import json
import os
import time
import uuid
from pathlib import Path

import psutil

from . import task_center as tasks
from .delivery_repair import _json_value


def migrate(db):
    db.execute('BEGIN IMMEDIATE')
    db.execute('''CREATE TABLE IF NOT EXISTS batches(
        id TEXT PRIMARY KEY,title TEXT NOT NULL,status TEXT NOT NULL,
        created REAL,updated REAL,cancel INTEGER DEFAULT 0,
        owner_pid INTEGER,owner_start REAL,lease_token TEXT)''')
    columns={row[1] for row in db.execute('PRAGMA table_info(tasks)')}
    for name,definition in [('batch_id','TEXT'),('batch_order','INTEGER')]:
        if name not in columns:db.execute(f'ALTER TABLE tasks ADD COLUMN {name} {definition}')
    db.execute('CREATE INDEX IF NOT EXISTS task_batch ON tasks(batch_id,batch_order)')


def enqueue(requests,*,registry=None,title='批量交付'):
    registry=registry or tasks.default_registry()
    requests=list(requests)
    if not requests or len(requests)>5000:raise ValueError('每批需包含1～5000个作品')
    prepared=[];seen=set()
    for req in requests:
        source=Path(req.input_dir).resolve();output=Path(req.output_dir).resolve()
        if not source.is_dir():raise ValueError('输入目录不存在：'+str(source))
        identity=os.path.normcase(str(source))
        if identity in seen:raise ValueError('同一批次不能重复添加输入目录：'+str(source))
        seen.add(identity)
        rows=tasks.input_snapshot(source)
        if not rows:raise ValueError('输入目录没有视频：'+str(source))
        # Freeze financial/report settings once, without storing model credentials.
        if req.deliver_cost and req.report_profile is None:
            from .works import _report_snapshot
            req=dataclasses.replace(req,report_profile=_report_snapshot())
        prepared.append((uuid.uuid4().hex,req,source,output,rows))
    batch=uuid.uuid4().hex;now=time.time()
    with registry.db() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('INSERT INTO batches(id,title,status,created,updated) VALUES(?,?,?,?,?)',
                   (batch,str(title)[:200],'queued',now,now))
        for order,(task,req,source,output,rows) in enumerate(prepared,1):
            db.execute('''INSERT INTO tasks(id,title,source,output,status,stage,updated,journal,request,inputs,imported,batch_id,batch_order)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',(task,req.title,str(source),str(output),'queued',
                f'整批队列：第{order}/{len(prepared)}个作品',now,'',
                json.dumps(_json_value(req),ensure_ascii=False),json.dumps(rows,ensure_ascii=False),0,batch,order))
    return batch


def recover(registry):
    registry.recover()
    with registry.db() as db:
        db.execute('BEGIN IMMEDIATE')
        for row in db.execute("SELECT * FROM batches WHERE status IN ('running','stopping')").fetchall():
            if not registry.alive(row['owner_pid'],row['owner_start']):
                db.execute("UPDATE batches SET status='interrupted',owner_pid=NULL,lease_token=NULL,updated=? WHERE id=?",(time.time(),row['id']))


def get(batch,*,registry=None):
    registry=registry or tasks.default_registry();recover(registry)
    with registry.db() as db:
        row=db.execute('SELECT * FROM batches WHERE id=?',(batch,)).fetchone()
        if row is None:raise ValueError('整批队列不存在')
        result=dict(row)
        result['tasks']=[dict(r) for r in db.execute('SELECT id,title,status,stage,batch_order,ok,failed FROM tasks WHERE batch_id=? ORDER BY batch_order',(batch,))]
    return result


def cancel(batch,*,registry=None):
    registry=registry or tasks.default_registry()
    with registry.db() as db:
        db.execute("UPDATE batches SET cancel=1,status=CASE WHEN status='running' THEN 'stopping' ELSE 'stopped' END,updated=? WHERE id=? AND status!='complete'",(time.time(),batch))
        db.execute("UPDATE tasks SET cancel=1,status='stopping' WHERE batch_id=? AND status='running'",(batch,))


def run(batch,log=lambda *_:None,should_stop=lambda:False,*,registry=None,
        progress=lambda *_:None,on_journal=lambda _:None):
    """Emit (title, channel, message); isolate failed works and preserve queued ones."""
    registry=registry or tasks.default_registry();recover(registry)
    token=uuid.uuid4().hex;owner=psutil.Process(os.getpid()).create_time()
    with registry.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT * FROM batches WHERE id=?',(batch,)).fetchone()
        if row is None:raise ValueError('整批队列不存在')
        if row['status'] in tasks.ACTIVE:raise ValueError('该整批队列正在另一个窗口或进程中执行')
        if db.execute("SELECT 1 FROM tasks WHERE batch_id=? AND status IN ('running','stopping')",(batch,)).fetchone():
            raise ValueError('队列内仍有单个作品正在运行，请先等待或停止')
        db.execute("UPDATE batches SET status='running',cancel=0,owner_pid=?,owner_start=?,lease_token=?,updated=? WHERE id=?",(os.getpid(),owner,token,time.time(),batch))
        work_ids=[r[0] for r in db.execute("SELECT id FROM tasks WHERE batch_id=? ORDER BY batch_order",(batch,))]
    def stopped():
        if should_stop():return True
        with registry.db() as db:
            row=db.execute('SELECT cancel,lease_token FROM batches WHERE id=?',(batch,)).fetchone()
        return not row or bool(row['cancel']) or row['lease_token']!=token
    ok=failed=0;final='partial'
    try:
        for index,task in enumerate(work_ids,1):
            if stopped():break
            data=registry.get(task)
            if data['status']=='complete':continue
            title=data['title']
            def emit(channel,message,name=title):log(name,channel,message)
            def report(stage,percent):progress(f'作品 {index}/{len(work_ids)} · {stage}',percent)
            try:
                a,b=tasks.execute(task,emit,stopped,registry=registry,
                    kind='new' if not data['attempt'] else 'resume',batch_token=token,
                    progress=report,on_journal=on_journal)
                ok+=a;failed+=b
            except Exception as error:
                # Validation failures can precede claim(); record them, too. Never
                # overwrite a task leased by somebody else.
                current=registry.get(task)
                message=f'作品未完成 — {type(error).__name__}：{error}；其他作品继续'
                if current['status'] not in tasks.ACTIVE:
                    registry.event(task,'main',message)
                    registry.finish(task,'failed',failed=1)
                emit('main',message);failed+=1
            if registry.get(task)['status']=='stopped':break
        with registry.db() as db:
            statuses=[r[0] for r in db.execute('SELECT status FROM tasks WHERE batch_id=?',(batch,))]
        final='stopped' if stopped() or 'stopped' in statuses else 'complete' if statuses and all(s=='complete' for s in statuses) else 'partial'
        return ok,failed
    finally:
        with registry.db() as db:
            db.execute('''UPDATE batches SET status=?,owner_pid=NULL,lease_token=NULL,updated=?
                WHERE id=? AND lease_token=?''',(final,time.time(),batch,token))

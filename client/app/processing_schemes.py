"""Named, portable processing recipes. Paths, keys and activation are never stored."""
from __future__ import annotations

import dataclasses
import contextlib
import json
import sqlite3
import time
import uuid
from pathlib import Path

from .dedup.processor import VIDEO_MODES,VideoSettings
from .dedup.settings_store import _path

SCHEMA='videoassistant.processing-scheme.v1'
DELIVERIES=('deliver_report','deliver_cost','deliver_storyboard','deliver_clips','deliver_poster',
            'deliver_engineering','deliver_editor_capture','deliver_demo_video','deliver_assets',
            'deliver_proof','deliver_rails','rail_transcript')


def validate(value):
    if not isinstance(value,dict) or value.get('schema')!=SCHEMA:raise ValueError('不是支持的处理方案，请检查方案版本')
    if set(value)-{'schema','name','mode','settings','options'}:raise ValueError('方案含有不支持的字段')
    name=value.get('name')
    if not isinstance(name,str) or not name.strip() or len(name.strip())>80 or any(ord(c)<32 for c in name):raise ValueError('方案名称需为1～80个可见字符')
    if value.get('mode') not in VIDEO_MODES:raise ValueError('方案处理模式不受支持')
    raw=value.get('settings')
    if not isinstance(raw,dict):raise ValueError('方案缺少处理参数')
    defaults=dataclasses.asdict(VideoSettings())
    if set(raw)-set(defaults):raise ValueError('方案包含未知处理参数，请更新程序或检查方案版本')
    for key,v in raw.items():
        default=defaults[key]
        if isinstance(default,bool):valid=isinstance(v,bool)
        elif isinstance(default,int):valid=isinstance(v,int) and not isinstance(v,bool)
        elif isinstance(default,float):valid=isinstance(v,(int,float)) and not isinstance(v,bool)
        else:valid=isinstance(v,type(default))
        if not valid:raise ValueError('方案参数类型错误：'+key)
    settings=VideoSettings(**raw);settings.validate()
    options=value.get('options',{})
    if not isinstance(options,dict) or set(options)-{*DELIVERIES,'merge_episodes','whisper_model'}:raise ValueError('方案包含未知交付选项')
    for key in DELIVERIES:
        if key in options and not isinstance(options[key],bool):raise ValueError('交付开关类型错误：'+key)
    count=options.get('merge_episodes',1)
    if not isinstance(count,int) or isinstance(count,bool) or not 1<=count<=99:raise ValueError('合并集数须为1～99')
    if settings.merge_full_series and count!=1:raise ValueError('按集数合并与整剧分段不能同时启用')
    if options.get('whisper_model','small') not in ('tiny','base','small','medium'):raise ValueError('转写模型不受支持')
    if options.get('rail_transcript') and not options.get('deliver_rails'):raise ValueError('对白转写需要同时启用分轨长图')
    return dict(schema=SCHEMA,name=name.strip(),mode=value['mode'],settings=dataclasses.asdict(settings),options=dict(options))


class Store:
    def __init__(self,path=None):
        self.path=Path(path or _path().parent/'processing-schemes.sqlite3');self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:db.execute('CREATE TABLE IF NOT EXISTS schemes(id TEXT PRIMARY KEY,name TEXT UNIQUE COLLATE NOCASE,payload TEXT,updated REAL)')
    @contextlib.contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=5)
        try:
            with db:yield db
        finally:db.close()
    def list(self):
        with self.connect() as db:
            return [dict(id=r[0],name=r[1],updated=r[2]) for r in db.execute('SELECT id,name,updated FROM schemes ORDER BY updated DESC,name')]
    def get(self,key):
        with self.connect() as db:row=db.execute('SELECT payload FROM schemes WHERE id=?',(key,)).fetchone()
        if row is None:raise ValueError('方案不存在或已被删除')
        return validate(json.loads(row[0]))
    def save(self,value,*,key=None):
        value=validate(value);key=key or uuid.uuid4().hex
        try:
            with self.connect() as db:
                if db.execute('SELECT 1 FROM schemes WHERE id=?',(key,)).fetchone():
                    db.execute('UPDATE schemes SET name=?,payload=?,updated=? WHERE id=?',(value['name'],json.dumps(value,ensure_ascii=False),time.time(),key))
                else:db.execute('INSERT INTO schemes VALUES(?,?,?,?)',(key,value['name'],json.dumps(value,ensure_ascii=False),time.time()))
        except sqlite3.IntegrityError:raise ValueError('已有同名方案，请改名或选择更新原方案') from None
        return key
    def delete(self,key):
        with self.connect() as db:db.execute('DELETE FROM schemes WHERE id=?',(key,))
    def import_file(self,path):
        path=Path(path)
        if path.stat().st_size>1024*1024:raise ValueError('方案文件不能超过1MB')
        return self.save(json.loads(path.read_text(encoding='utf-8-sig')))
    def export_file(self,key,path):
        path=Path(path);data=self.get(key)
        # Avoid overwriting the live database with a mistakenly selected path.
        if path.resolve()==self.path.resolve():raise ValueError('不能覆盖方案库文件')
        import tempfile,os
        path.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as f:
            temporary=Path(f.name);json.dump(data,f,ensure_ascii=False,indent=2)
        try:os.replace(temporary,path)
        finally:temporary.unlink(missing_ok=True)
        return path

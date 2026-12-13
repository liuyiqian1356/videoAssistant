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
            'deliver_engineering','deliver_editor_capture','deliver_workbench','deliver_demo_video','deliver_assets',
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
    def list(self,*,include_builtins=False):
        if include_builtins:
            return [dict(id=key,name=value['name'],updated=0,builtin=True) for key,value in builtins().items()]+self.list()
        with self.connect() as db:
            return [dict(id=r[0],name=r[1],updated=r[2]) for r in db.execute('SELECT id,name,updated FROM schemes ORDER BY updated DESC,name')]
    def get(self,key):
        if key in builtins():return builtins()[key]
        with self.connect() as db:row=db.execute('SELECT payload FROM schemes WHERE id=?',(key,)).fetchone()
        if row is None:raise ValueError('方案不存在或已被删除')
        return validate(json.loads(row[0]))
    def save(self,value,*,key=None):
        if key in BUILTIN_DESCRIPTIONS:raise ValueError('预置方案不能覆盖，请使用保存当前为新方案')
        value=validate(value);key=key or uuid.uuid4().hex
        try:
            with self.connect() as db:
                if db.execute('SELECT 1 FROM schemes WHERE id=?',(key,)).fetchone():
                    db.execute('UPDATE schemes SET name=?,payload=?,updated=? WHERE id=?',(value['name'],json.dumps(value,ensure_ascii=False),time.time(),key))
                else:db.execute('INSERT INTO schemes VALUES(?,?,?,?)',(key,value['name'],json.dumps(value,ensure_ascii=False),time.time()))
        except sqlite3.IntegrityError:raise ValueError('已有同名方案，请改名或选择更新原方案') from None
        return key
    def delete(self,key):
        if key in BUILTIN_DESCRIPTIONS:raise ValueError('预置方案不能删除，可保存自己的方案')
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


BUILTIN_DESCRIPTIONS={
 'builtin:standard':'日常交付：智能去重、海报、AI分镜脚本、工程图及HTML工作台。演示视频、分镜报告、固定时长素材和剪辑器截图关闭。',
 'builtin:series':'先整剧合并去重复片尾，再按2分钟分集；末集不足2分钟并入前集。交付内容与标准交付一致。',
 'builtin:video-only':'只转码输出剧集视频，不生成海报、分镜、资产或演示。适合先交付成片，减少AI请求等待。剧名和简介仍按原流程生成。',
 'builtin:proof':'完整制作资料：在标准交付基础上增加资产库与设定图、结构化证明包。AI图片和分镜分析会增加处理时间。',
}


def builtins():
    from .dedup.processor import PRESETS,SMART,NORMAL
    base={key:False for key in DELIVERIES}
    base.update(deliver_storyboard=True,deliver_poster=True,deliver_engineering=True,deliver_workbench=True,merge_episodes=1,whisper_model='small')
    def item(name,mode,settings,options):return validate(dict(schema=SCHEMA,name=name,mode=mode,settings=dataclasses.asdict(settings),options=options))
    return {
      'builtin:standard':item('标准交付 · HTML工作台',SMART,PRESETS[SMART],dict(base)),
      'builtin:series':item('整剧合并 · 2分钟分集',SMART,dataclasses.replace(PRESETS[SMART],merge_full_series=True,long_video_segment_minutes=2,long_video_min_tail_minutes=2),dict(base)),
      'builtin:video-only':item('轻量转码 · 仅输出成片',NORMAL,VideoSettings(),dict({key:False for key in DELIVERIES},merge_episodes=1,whisper_model='small')),
      'builtin:proof':item('完整制作资料 · 资产与证明包',SMART,PRESETS[SMART],dict(base,deliver_assets=True,deliver_proof=True)),
    }

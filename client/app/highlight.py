"""Bounded local highlight ranking and user-reviewed, sample-aligned hook exports."""
from __future__ import annotations
from .process_utils import managed_popen
import dataclasses
import hashlib
import json
import math
import queue
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
from .dedup.processor import probe, process_video, VideoSettings, NORMAL, ProcessingCancelled
from .media_tools import executable
from .process_utils import hidden_process_options
from .project_store import write_json

SCHEMA=1
STEP=2.0


def fingerprint(path,stop=lambda:False):
    path=Path(path);before=path.stat();digest=hashlib.sha256()
    with path.open('rb') as stream:
        while block:=stream.read(1024*1024):
            if stop():raise ProcessingCancelled()
            digest.update(block)
    after=path.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise ValueError('分析期间源视频发生变化，请重试')
    return digest.hexdigest()


def _blocks(command,size,stop,timeout):
    """The queue keeps pipe memory bounded and cancellation off the blocking reader."""
    with tempfile.TemporaryFile(mode='w+t',encoding='utf-8',errors='replace') as errors:
        process=managed_popen(command,stdout=subprocess.PIPE,stderr=errors,**hidden_process_options())
        chunks=queue.Queue(maxsize=3);done=threading.Event()
        def reader():
            try:
                while not done.is_set():
                    data=process.stdout.read(size)
                    while not done.is_set():
                        try:chunks.put(data,timeout=.1);break
                        except queue.Full:continue
                    if not data:break
            finally:done.set()
        thread=threading.Thread(target=reader,daemon=True);thread.start();deadline=time.monotonic()+timeout
        try:
            while True:
                if stop():raise ProcessingCancelled()
                if time.monotonic()>deadline:raise RuntimeError('素材分析超时，请检查源视频或改用较短素材')
                try:data=chunks.get(timeout=.15)
                except queue.Empty:
                    if done.is_set():break
                    continue
                if not data:break
                yield data
            process.wait(timeout=5)
            if process.returncode:
                errors.seek(0);raise RuntimeError(f'FFmpeg退出码{process.returncode}：{errors.read()[-1600:]}')
        finally:
            done.set()
            if process.poll() is None:
                process.terminate()
                try:process.wait(timeout=3)
                except subprocess.TimeoutExpired:process.kill();process.wait()
            thread.join(timeout=2);process.stdout.close()


def _normalize(values):
    values=np.asarray(values,float)
    if not len(values):return values
    low,high=np.percentile(values,[10,90])
    if high-low<1e-8:return np.full_like(values,.5 if high>0 else 0)
    return np.clip((values-low)/(high-low),0,1)


def rank_windows(features,duration,clip_seconds,count):
    if not math.isfinite(duration) or duration<.5:raise ValueError('视频过短或时长无效')
    if not 2<=clip_seconds<=60 or not isinstance(count,int) or isinstance(count,bool) or not 1<=count<=20:raise ValueError('候选数量须为1～20，每段时长须为2～60秒')
    if not features:return []
    motion=_normalize([x['motion'] for x in features]);audio=_normalize([x.get('audio',0) for x in features]);detail=_normalize([x['detail'] for x in features])
    scores=(.5*motion+.3*audio+.2*detail)
    scored=[]
    length=min(duration,clip_seconds)
    for i,f in enumerate(features):
        # Black/title slates should not win on a single scene flash.
        quality=1 if 12<f['light']<245 and f['detail']>3 else .2
        center=float(f['at']);start=max(0,min(duration-length,center-length*.35));end=start+length
        indexes=[j for j,v in enumerate(features) if start<=v['at']<end]
        score=float(np.mean(scores[indexes or [i]]))*quality
        if score<.13:continue
        scored.append(dict(start=round(start,3),end=round(end,3),signalScore=round(score*100,1),
            score=round(score*100,1),reason='画面变化、声音强度与画面细节综合评分',scoreSource='local'))
    selected=[]
    for row in sorted(scored,key=lambda x:(-x['score'],x['start'])):
        if any(max(0,min(row['end'],s['end'])-max(row['start'],s['start']))>.15*length for s in selected):continue
        selected.append(row)
        if len(selected)>=count:break
    return selected


def analyze(source,cache_dir,clip_seconds=12,count=6,*,use_ai=False,stop=lambda:False,log=lambda *_:None,progress=lambda *_:None):
    if not math.isfinite(float(clip_seconds)) or not 2<=float(clip_seconds)<=60 or not isinstance(count,int) or isinstance(count,bool) or not 1<=count<=20:
        raise ValueError('候选数量须为1～20，每段时长须为2～60秒')
    source=Path(source).resolve()
    info=probe(source);duration=info.get('video_duration') or info['duration']
    digest=fingerprint(source,stop);cache=Path(cache_dir);cache.mkdir(parents=True,exist_ok=True)
    datafile=cache/f'{digest}-signals-{SCHEMA}.json'
    features=None
    if datafile.is_file():
        try:
            value=json.loads(datafile.read_text(encoding='utf-8'))
            if value.get('fingerprint')==digest and value.get('schema')==SCHEMA:features=value['features']
        except (ValueError,OSError,KeyError):pass
    if features is None:
        ff=executable('ffmpeg');base=[ff,'-v','error','-nostdin','-i',str(source)]
        features=[];previous=None;size=96*54
        for n,block in enumerate(_blocks([*base,'-an','-vf','fps=1/2,scale=96:54,format=gray','-pix_fmt','gray','-f','rawvideo','pipe:1'],size,stop,max(90,min(900,duration*.3)))):
            if len(block)!=size:raise RuntimeError('画面采样返回了不完整帧')
            image=np.frombuffer(block,np.uint8).astype(float).reshape(54,96)
            features.append(dict(at=min(duration-.001,n*STEP+1),light=float(image.mean()),detail=float(image.std()),
                motion=float(np.abs(image-previous).mean()) if previous is not None else 0,audio=0))
            previous=image
            if n%15==0:progress(f'高光分析 · 已扫描 {min(duration,n*STEP):.0f}/{duration:.0f} 秒',min(70,int(n*STEP/duration*70)))
        if info['has_audio']:
            size=8000*2*2
            for n,block in enumerate(_blocks([*base,'-vn','-ac','1','-ar','8000','-f','s16le','pipe:1'],size,stop,max(90,min(900,duration*.3)))):
                if n<len(features):
                    samples=np.frombuffer(block[:len(block)//2*2],np.int16).astype(float)/32768
                    features[n]['audio']=float(np.sqrt(np.mean(samples*samples))) if len(samples) else 0
        write_json(datafile,dict(schema=SCHEMA,fingerprint=digest,features=features))
    else:log('delivery',f'{source.name}：复用已校验的画面/声音分析缓存')
    rows=rank_windows(features,duration,float(clip_seconds),count)
    if use_ai and rows:
        try:
            from .ai_storyboard.routing import vision_client,route_label
            from .ai_storyboard.retry import run_model_task, single_attempt
            from .storyboard.ffmpeg_tools import extract_frame
            client=single_attempt(vision_client())
            for i,row in enumerate(rows):
                if stop():raise ProcessingCancelled()
                try:
                    frame=cache/f'{digest}-{row["start"]:.3f}.jpg'
                    if not frame.is_file():extract_frame(source,frame,(row['start']+row['end'])/2)
                    def score():
                        text=client.describe('评估短视频候选镜头，不编造对白和前后剧情。只返回JSON。',
                            '按人物情绪、冲突和视觉吸引力给候选画面评分0到100，并用一句中文解释。返回 {"score":数字,"reason":"说明"}。仅有一张中间帧，无法确定的信息不要推断。',[frame])
                        import re
                        match=re.search(r'\{[\s\S]*\}',text);result=json.loads(match.group() if match else text)
                        score=float(result['score'])
                        if not math.isfinite(score) or not 0<=score<=100:raise ValueError('视觉评分不在0～100')
                        if not isinstance(result.get('reason'),str):raise ValueError('视觉评分缺少说明')
                        return score,result['reason'][:300]
                    result=run_model_task(score,label=f'高光候选{i+1}视觉评分',log=log,should_stop=stop,model_client=client)
                    if result is None:raise ProcessingCancelled()
                    (ai,reason),_attempts=result
                    row.update(score=round(.6*ai+.4*row['signalScore'],1),reason=reason,scoreSource='ai+local',model=route_label(client))
                except ProcessingCancelled:raise
                except Exception as error:
                    log('delivery',f'高光候选{i+1}视觉评分失败，保留本地评分并继续其他候选 — {error}；调用模型：{route_label(client)}')
        except ProcessingCancelled:raise
        except Exception as error:
            if stop():raise ProcessingCancelled()
            log('delivery',f'AI高光评分不可用，保留本地候选供人工确认 — {error}')
    for i,row in enumerate(sorted(rows,key=lambda x:-x['score']),1):
        row.update(id=hashlib.sha256(f'{digest}:{row["start"]}:{row["end"]}'.encode()).hexdigest()[:20],
            source=str(source),fingerprint=digest,sourceDuration=duration,rank=i,role='body')
    rows.sort(key=lambda x:-x['score'])
    write_json(cache/f'{digest}-candidates.json',dict(source=source.name,fingerprint=digest,candidates=rows))
    progress('高光候选已生成',100)
    return rows


def validate_items(items):
    if not items:raise ValueError('请先把候选加入编排列表')
    if len(items)>100:raise ValueError('一次最多编排100段')
    for item in items:
        start,end=float(item['start']),float(item['end'])
        if not math.isfinite(float(item['sourceDuration'])) or not math.isfinite(start+end) or start<0 or end-start<.5 or end>float(item['sourceDuration'])+.001:
            raise ValueError('入出点无效，每段至少0.5秒且不能超出源视频')
        if not Path(item['source']).is_file():raise ValueError('源视频已移动：'+Path(item['source']).name)


def export_timeline(items,target,stop=lambda:False,log=lambda *_:None,progress=lambda *_:None):
    validate_items(items);target=Path(target).resolve()
    if target.suffix.lower()!='.mp4':raise ValueError('成片文件须为MP4')
    if target in [Path(i['source']).resolve() for i in items]:raise ValueError('输出不能覆盖源视频')
    target.parent.mkdir(parents=True,exist_ok=True)
    cache=target.parent/('.'+target.stem+'-hook-cache');cache.mkdir(exist_ok=True)
    # Bind exported ranges to exact source bytes, not just names or approximate durations.
    verified={}
    for item in items:
        path=Path(item['source']).resolve()
        if path not in verified:verified[path]=fingerprint(path,stop)
        if verified[path]!=item['fingerprint']:raise ValueError('源视频内容已变化，请重新分析：'+path.name)
    parts=[];job=cache/'job.json';old={}
    if job.is_file():
        try:old=json.loads(job.read_text(encoding='utf-8')).get('completed',{})
        except ValueError:pass
    completed=dict(old);write_json(job,dict(items=items,completed=completed,status='running'))
    try:
        for n,item in enumerate(items,1):
            if stop():raise ProcessingCancelled()
            key=hashlib.sha256(json.dumps([SCHEMA,item['fingerprint'],item['start'],item['end']],sort_keys=True).encode()).hexdigest()
            part=cache/(key+'.mp4');valid=False
            if part.is_file() and completed.get(key):
                with part.open('rb') as stream:valid=hashlib.file_digest(stream,'sha256').hexdigest()==completed[key]
            if not valid:
                info=probe(Path(item['source']));duration=info.get('video_duration') or info['duration']
                settings=VideoSettings(trim_head=item['start'],trim_tail=max(0,duration-item['end']),speed=1,crop_percent=0,
                    brightness=0,contrast=1,saturation=1,sharpen=0,auto_quality=False,deinterlace='off')
                progress(f'钩子编排 · 输出第{n}/{len(items)}段',int((n-1)/len(items)*80))
                process_video(Path(item['source']),cache,NORMAL,settings,stop,filename=part.name,on_log=lambda m:log('delivery',m))
                with part.open('rb') as stream:completed[key]=hashlib.file_digest(stream,'sha256').hexdigest()
                write_json(job,dict(items=items,completed=completed,status='running'))
            parts.append(part)
        with tempfile.TemporaryDirectory(prefix='.hook-publish-',dir=target.parent) as folder:
            staged=Path(folder)/'final.mp4'
            if len(parts)>1:
                from .video_merge import merge_episode_group
                merge_episode_group(parts,staged,stop,lambda m:progress('钩子编排 · '+m,90))
            else:
                import shutil
                shutil.copyfile(parts[0],staged)
            if stop():raise ProcessingCancelled()
            staged.replace(target)
        write_json(target.with_suffix('.timeline.json'),dict(schema=1,createdAt=time.time(),items=items,sourceOrigin='original_excerpt'))
        write_json(job,dict(items=items,completed=completed,status='complete'))
    except BaseException as error:
        write_json(job,dict(items=items,completed=completed,status='failed',error=str(error)));raise
    log('delivery',f'钩子成片已交付：{target.name}（{len(items)}段，保留原声）')
    _record_export(target,items,log)
    progress('钩子成片已完成',100);return target


_PROJECT_FIELDS=('id','source','fingerprint','sourceDuration','start','end','role','score','signalScore','scoreSource','reason','rank','model')


def _project_rows(rows,base,limit):
    if not isinstance(rows,list) or len(rows)>limit:raise ValueError('剪辑项目片段数量无效')
    result=[]
    for raw in rows:
        if not isinstance(raw,dict):raise ValueError('剪辑项目片段格式无效')
        row={k:raw[k] for k in _PROJECT_FIELDS if k in raw}
        if not isinstance(row.get('source'),str):raise ValueError('剪辑项目缺少源视频路径')
        source=Path(row['source'])
        row['source']=str((base/source).resolve() if not source.is_absolute() else source.resolve())
        if not isinstance(row.get('fingerprint'),str) or len(row['fingerprint'])!=64 or any(c not in '0123456789abcdef' for c in row['fingerprint']):
            raise ValueError('剪辑项目缺少有效源文件指纹，请重新分析')
        if row.get('role') not in ('hook','body'):raise ValueError('剪辑项目片段类型无效')
        try:
            row.update(start=float(row['start']),end=float(row['end']),sourceDuration=float(row['sourceDuration']))
        except (KeyError,ValueError,TypeError):raise ValueError('剪辑项目入出点无效') from None
        # Missing media can be relocated by the user before export; don't erase an unfinished project.
        if not math.isfinite(row['start']+row['end']+row['sourceDuration']) or row['start']<0 or row['end']-row['start']<.5 or row['end']>row['sourceDuration']+.001:
            raise ValueError('剪辑项目入出点超出范围')
        row.setdefault('reason','已保存的候选');row.setdefault('scoreSource','local');row.setdefault('score',0)
        result.append(row)
    return result


def save_project(path,candidates,timeline,*,seconds=12,count=6,use_ai=False):
    path=Path(path).resolve()
    if path.suffix.lower()!='.json':raise ValueError('剪辑项目须保存为JSON文件')
    if not math.isfinite(float(seconds)) or not 2<=float(seconds)<=60 or isinstance(count,bool) or not isinstance(count,int) or not 1<=count<=20:
        raise ValueError('每段时长须为2～60秒，候选数须为1～20')
    candidates=_project_rows(candidates,path.parent,2000);timeline=_project_rows(timeline,path.parent,100)
    if not candidates and not timeline:raise ValueError('没有可保存的候选或编排')
    if any(Path(row['source'])==path for row in candidates+timeline):raise ValueError('剪辑项目不能覆盖源视频')
    write_json(path,dict(schema=1,type='videoAssistant-highlight-project',candidates=candidates,timeline=timeline,
                         settings=dict(seconds=float(seconds),count=count,useAI=bool(use_ai)),updatedAt=time.time()))
    return path


def load_project(path):
    path=Path(path).resolve()
    if path.stat().st_size>10*1024*1024:raise ValueError('剪辑项目文件超过10MB')
    data=json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data,dict) or data.get('schema')!=1 or data.get('type')!='videoAssistant-highlight-project':
        raise ValueError('不是受支持的高光剪辑项目')
    candidates=_project_rows(data.get('candidates',[]),path.parent,2000)
    timeline=_project_rows(data.get('timeline',[]),path.parent,100)
    settings=data.get('settings',{})
    if not isinstance(settings,dict):raise ValueError('剪辑项目设置无效')
    seconds=float(settings.get('seconds',12));count=settings.get('count',6)
    if not math.isfinite(seconds) or not 2<=seconds<=60 or not isinstance(count,int) or isinstance(count,bool) or not 1<=count<=20:
        raise ValueError('剪辑项目设置超出范围')
    missing=sorted({r['source'] for r in candidates+timeline if not Path(r['source']).is_file()})
    return dict(candidates=candidates,timeline=timeline,settings=dict(seconds=seconds,count=count,useAI=bool(settings.get('useAI',False))),missing=missing)


def export_history(folder):
    path=Path(folder)/'.highlight-history.json'
    if not path.is_file():return []
    data=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data,list):raise ValueError('高光导出历史格式无效')
    return data[:200]


def _record_export(target,items,log,cover=None):
    try:
        target=Path(target);history=export_history(target.parent)
        entry=dict(file=target.name,createdAt=time.time(),segments=len(items),duration=sum(i['end']-i['start'] for i in items),
                   timeline=target.with_suffix('.timeline.json').name,cover=Path(cover).name if cover else '')
        history=[entry]+[row for row in history if row.get('file')!=entry['file']]
        write_json(target.parent/'.highlight-history.json',history[:200])
    except Exception as error:log('delivery',f'导出历史记录失败 — {error}；成片已保留')


def export_candidates(items,folder,stop=lambda:False,log=lambda *_:None,progress=lambda *_:None):
    """Independent clip and cover steps; retries reuse only hash-matched outputs."""
    from .storyboard.ffmpeg_tools import extract_frame
    from PIL import Image
    folder=Path(folder).resolve();folder.mkdir(parents=True,exist_ok=True)
    items=_project_rows(items,folder,20)
    if not items:raise ValueError('请先分析候选')
    state_path=folder/'高光导出清单.json';old={}
    if state_path.is_file():
        data=json.loads(state_path.read_text(encoding='utf-8'))
        old={row['id']:row for row in data.get('items',[]) if isinstance(row,dict) and row.get('id')}
    rows=[]
    def checksum(path):
        return fingerprint(path,stop)
    def valid(path,expected):
        return path.is_file() and bool(expected) and checksum(path)==expected
    for index,item in enumerate(items,1):
        if stop():raise ProcessingCancelled()
        key=hashlib.sha256(json.dumps([SCHEMA,item['fingerprint'],item['start'],item['end']],sort_keys=True).encode()).hexdigest()[:20]
        target=folder/f'高光_{index:02d}_{key}.mp4';cover=target.with_suffix('.jpg');previous=old.get(key,{})
        row=dict(id=key,source=Path(item['source']).name,start=item['start'],end=item['end'],score=item['score'],
                 file=target.name,cover=cover.name,status='running',videoStatus='pending',coverStatus='pending')
        rows.append(row)
        try:
            if checksum(Path(item['source']))!=item['fingerprint']:raise ValueError('源视频内容已变化，请重新分析')
            if previous.get('file')==target.name and valid(target,previous.get('videoSHA256')):
                log('delivery',f'高光{index}：复用已校验的成片')
            else:export_timeline([item],target,stop,log,lambda text,value:progress(f'高光{index}/{len(items)} · '+text,int(((index-1)+(value or 0)/100)/len(items)*100)))
            row.update(videoStatus='complete',videoSHA256=checksum(target))
        except ProcessingCancelled:raise
        except Exception as error:row.update(videoStatus='failed',error=f'视频导出：{type(error).__name__}：{error}')
        if row['videoStatus']=='complete':
            try:
                if not (previous.get('cover')==cover.name and valid(cover,previous.get('coverSHA256'))):
                    with tempfile.TemporaryDirectory(prefix='.highlight-cover-',dir=folder) as temporary:
                        staged=Path(temporary)/'cover.jpg'
                        extract_frame(target,staged,(item['end']-item['start'])/2)
                        with Image.open(staged) as image:image.verify()
                        if stop():raise ProcessingCancelled()
                        staged.replace(cover)
                row.update(coverStatus='complete',coverSHA256=checksum(cover))
                _record_export(target,[item],log,cover)
            except ProcessingCancelled:raise
            except Exception as error:row.update(coverStatus='failed',error=f'封面提取：{type(error).__name__}：{error}')
        row['status']='complete' if row['videoStatus']==row['coverStatus']=='complete' else 'failed'
        write_json(state_path,dict(schema=1,items=rows,updatedAt=time.time()))
        if row['status']=='failed':log('delivery',f'高光{index}导出失败 — {row["error"]}；继续其他候选')
        else:log('delivery',f'高光{index}视频和封面已交付：{target.name}')
        progress(f'高光批量导出 · {index}/{len(items)}',int(index/len(items)*100))
    failures=sum(row['status']=='failed' for row in rows)
    if failures:raise RuntimeError(f'{failures} 个候选未完整导出，详见高光导出清单.json；重试仅补充缺失或校验未通过的文件')
    return rows

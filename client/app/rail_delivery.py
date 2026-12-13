"""Paginated, source-backed video/audio/dialogue rail artwork."""
from __future__ import annotations
import hashlib
import contextlib
import html
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid

import numpy as np
from PIL import Image, ImageDraw, ImageOps
from .dedup.processor import ProcessingCancelled, probe
from .media_tools import executable
from .process_utils import hidden_process_options
from .project_store import load_project, write_json, media_path
from .project_preview import source_path
from .storyboard.workbench_render import _font, _wrap

WIDTH=2000
HEIGHT=1100
VERSION=1


def _digest(path,stop=lambda:False):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while block:=stream.read(1024*1024):
            if stop():raise ProcessingCancelled()
            digest.update(block)
    return digest.hexdigest()


def episodes(out):
    out=Path(out)
    try:
        root,items=load_project(out)
    except (OSError,ValueError,KeyError,TypeError):
        # One broken episode record must not hide every other episode.
        root=out/'AI分镜工程图'
        if not list(root.glob('episode-*.json')):root=out/'.delivery-cache/demo-project'
        items=[]
        for path in sorted(root.glob('episode-*.json')):
            try:items.append(json.loads(path.read_text(encoding='utf-8')))
            except (OSError,ValueError) as error:
                try:number=int(path.stem.split('-')[-1])
                except ValueError:continue
                items.append(dict(episode=number,durationMs=0,shots=[],_load_error=f'工程记录读取失败：{error}'))
    records={int(item['episode']):dict(item,railRoot=str(root)) for item in items}
    for path in sorted((out/'.delivery-cache').glob('analysis-*.json')):
        try:number=int(path.stem.split('-')[-1])
        except ValueError:continue
        try:data=json.loads(path.read_text(encoding='utf-8'))
        except (OSError,ValueError) as error:
            records[number]=dict(episode=number,durationMs=0,shots=[],_load_error=f'分析缓存读取失败：{error}')
            continue
        transcript=data.get('transcript',[])
        if number not in records:
            records[number]=dict(episode=number,sourceFile=data.get('video_path'),durationMs=round(float(data['duration'])*1000),
                railRoot=str(out),shots=[dict(index=s.get('index',i),startMs=round(s['start']*1000),endMs=round(s['end']*1000),
                    frameFile=s.get('frame_path'),analysis={}) for i,s in enumerate(data.get('scenes',[]),1)])
        records[number]['transcript']=transcript
    return [records[n] for n in sorted(records)]


def _wave(source, start, length, points, stop):
    # Decode only this page, at a bounded sample rate. Binary media stays binary.
    with tempfile.TemporaryDirectory(prefix='rail-audio-') as temp:
        folder=Path(temp);target=folder/'wave.f32'
        command=[executable('ffmpeg'),'-v','error','-nostdin','-y','-ss',str(start),'-t',str(length),'-i',str(source),
                 '-map','0:a:0','-ac','1','-ar','2000','-f','f32le',str(target)]
        with (folder/'errors.log').open('w+',encoding='utf-8',errors='replace') as errors:
            process=subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=errors,**hidden_process_options());began=time.monotonic()
            try:
                while process.poll() is None:
                    if stop():raise ProcessingCancelled()
                    if time.monotonic()-began>max(45,length*2):raise RuntimeError('音频波形提取超时')
                    time.sleep(.08)
                if process.returncode:
                    errors.seek(0);raise RuntimeError('音频波形提取失败：'+errors.read()[-2000:])
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:process.wait(timeout=3)
                    except subprocess.TimeoutExpired:process.kill();process.wait()
        values=np.fromfile(target,dtype='<f4');values=np.nan_to_num(values,nan=0,posinf=0,neginf=0)
        chunks=np.array_split(values,points)
        return np.asarray([float(np.max(np.abs(c))) if c.size else 0 for c in chunks])


def _render_page(record,source,info,start,end,page,pages,target,stop,log):
    image=Image.new('RGB',(WIDTH,HEIGHT),'#101b2a');draw=ImageDraw.Draw(image)
    title,body,small=_font(32),_font(23),_font(19)
    left,right=170,1950;length=end-start
    def x(seconds):return round(left+(seconds-start)/length*(right-left))
    draw.text((40,26),f"第{record['episode']}集 · 分轨时间轴",font=title,fill='#f0f5fc')
    draw.text((40,78),f"{source.name}  |  {start:.2f}–{end:.2f} 秒  |  第 {page}/{pages} 页",font=small,fill='#b7c8df')
    draw.text((40,125),'真实镜头参考 / 音频波形 / 已有转写对白；未转写的内容不会由模型猜测',font=small,fill='#a9c2de')
    for y,label in [(205,'镜头轨'),(455,'音频轨'),(710,'对白轨')]:
        draw.rounded_rectangle((25,y-10,1970,y+205),radius=12,fill='#1c2b3e')
        draw.text((44,y+8),label,font=body,fill='#cfe4ff')
    for i in range(9):
        t=start+length*i/8;xx=x(t)
        draw.line((xx,185,xx,940),fill='#314052',width=1)
        draw.text((xx-25,165),f'{t:.1f}s',font=small,fill='#9fb5d0')
    shots=[s for s in record.get('shots',[]) if s['startMs']/1000<end and s['endMs']/1000>start]
    for shot in shots:
        if stop():raise ProcessingCancelled()
        a,b=max(start,shot['startMs']/1000),min(end,shot['endMs']/1000);xx,xe=x(a),max(x(a)+2,x(b))
        draw.rectangle((xx,245,xe,393),outline='#81b7ed',width=2)
        draw.text((xx+3,213),str(shot['index']),font=small,fill='#8bc4ff')
        if xe-xx>=55:
            try:
                if shot.get('frameFile'):path=Path(shot['frameFile'])
                else:path=media_path(record['railRoot'],shot['previewPath'])
                with Image.open(path) as frame:thumb=ImageOps.contain(frame.convert('RGB'),(max(1,xe-xx-6),140))
                image.paste(thumb,(xx+3+(xe-xx-6-thumb.width)//2,249))
            except Exception as error:
                log('delivery',f"第{record['episode']}集镜头{shot['index']}参考帧不可用 — {type(error).__name__}：{error}")
        summary=(shot.get('analysis') or {}).get('segment_title') or f"镜头{shot['index']}"
        if xe-xx>=95:draw.text((xx+4,399),_wrap(summary,small,xe-xx-8)[0],font=small,fill='#d1e1f5')
    if info['has_audio']:
        peaks=_wave(source,start,length,right-left,stop)
        for i,peak in enumerate(peaks):
            amplitude=round(min(1,float(peak))*78);draw.line((left+i,560-amplitude,left+i,560+amplitude),fill='#53d3b5')
        draw.text((left,650),'原音轨实际振幅（单声道采样可视化）',font=small,fill='#9ecbc3')
    else:draw.text((left,540),'源视频无音轨',font=body,fill='#9fb0c5')
    cues=[c for c in record.get('transcript',[]) if float(c['start'])<end and float(c['end'])>start]
    lanes=[-1.0]*3;overflow=0
    for cue in cues:
        a,b=max(start,float(cue['start'])),min(end,float(cue['end']));xx,xe=x(a),x(b)
        lane=next((i for i,last in enumerate(lanes) if xx>=last+6),None)
        if lane is None:overflow+=1;continue
        width=max(80,xe-xx);width=min(width,right-xx);lanes[lane]=xx+width
        yy=750+lane*58
        draw.rounded_rectangle((xx,yy,xx+width,yy+50),radius=5,fill='#344d78',outline='#678ac4')
        text=str(cue['text']).replace('\n',' ');line=_wrap(text,small,max(1,width-10))[0]
        if line!=text:line=line[:-1]+'…'
        draw.text((xx+5,yy+10),line,font=small,fill='#f1f5ff')
    if not cues:draw.text((left,790),'此时段无已转写对白，不生成推测文本。',font=body,fill='#a9b9cd')
    draw.text((40,978),f"本页镜头 {len(shots)} 个 · 对白 {len(cues)} 条"+(f' · 密集对白 {overflow} 条详见配套JSON' if overflow else ''),font=small,fill='#a9bfd8')
    draw.text((40,1020),'长视频按固定时间分页，完整时间与原文保存在分轨清单.json；本图展示真实素材，不声明原片由AI生成。',font=small,fill='#8fa6c4')
    image.save(target,format='PNG')


def _export_rails(out, *, page_seconds=120, selected=None, should_stop=lambda:False, log=lambda *_:None, progress=lambda *_:None):
    if not isinstance(page_seconds,int) or not 30<=page_seconds<=600:raise ValueError('每页时间请设为30～600秒')
    out=Path(out).resolve();items=episodes(out)
    if selected is not None:items=[r for r in items if r['episode'] in set(selected)]
    if not items:raise ValueError('目录中没有分镜工程或内容分析缓存，请先完成内容分析')
    root=out/'分轨长图';root.mkdir(parents=True,exist_ok=True);manifest_path=root/'分轨清单.json'
    try:manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
    except (OSError,ValueError):manifest={'version':VERSION,'episodes':{}}
    ok=failed=0
    for record in items:
        if should_stop():raise ProcessingCancelled()
        number=record['episode'];key=str(number);old=manifest['episodes'].get(key,{})
        try:
            if record.get('_load_error'):raise ValueError(record['_load_error'])
            source=source_path(out,record);info=probe(source)
            expected=record.get('sourceFingerprint')
            actual=_digest(source,should_stop)
            if expected and expected!=actual:raise ValueError('源视频与工程记录的SHA-256不一致，请恢复原片后导出')
            signature=hashlib.sha256(json.dumps(dict(version=VERSION,source=actual,record=record,pageSeconds=page_seconds),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            if old.get('signature')==signature and old.get('status')=='complete' and old.get('files') and all(_valid_file(root,f,should_stop) for f in old['files']):
                log('delivery',f'第{number}集分轨长图已校验，复用已有交付');ok+=1;continue
            duration=info['duration'];pages=math.ceil(duration/page_seconds);generation=f'第{number:04d}集-{uuid.uuid4().hex[:10]}'
            with tempfile.TemporaryDirectory(prefix='.rail-',dir=root) as temp:
                stage=Path(temp);files=[]
                for i in range(pages):
                    if should_stop():raise ProcessingCancelled()
                    progress(f'第{number}集分轨图 · {i+1}/{pages}',round(i/pages*100))
                    filename=f'第{number:04d}集-分轨-{i+1:03d}.png';path=stage/filename
                    _render_page(record,source,info,i*page_seconds,min(duration,(i+1)*page_seconds),i+1,pages,path,should_stop,log)
                    files.append(dict(path=generation+'/'+filename,sha256=_digest(path,should_stop),start=i*page_seconds,end=min(duration,(i+1)*page_seconds)))
                if should_stop():raise ProcessingCancelled()
                destination=root/generation;os.replace(stage,destination)
                # TemporaryDirectory cleanup tolerates the renamed staging folder.
            manifest['episodes'][key]=dict(status='complete',episode=number,source=str(source),sourceSHA256=actual,signature=signature,
                duration=duration,files=files,transcript=record.get('transcript',[]),shots=record.get('shots',[]),error='')
            log('delivery',f'第{number}集分轨长图已交付：{len(files)} 页');ok+=1
        except ProcessingCancelled:raise
        except Exception as error:
            manifest['episodes'][key]=dict(old,status='failed',episode=number,error=f'{type(error).__name__}：{error}')
            log('delivery',f'第{number}集分轨长图失败 — {type(error).__name__}：{error}；其他集继续');failed+=1
        write_json(manifest_path,manifest)
    _index(root,manifest);progress('分轨长图导出结束',100)
    return dict(ok=ok,failed=failed,manifest=manifest_path)


def _index(root,manifest):
    rows=[]
    for key,item in sorted(manifest['episodes'].items(),key=lambda p:int(p[0])):
        links=' '.join(f'<a href="{html.escape(f["path"],quote=True)}">第{i}页</a>' for i,f in enumerate(item.get('files',[]),1) if _valid_file(root,f))
        rows.append(f'<section><h2>第{html.escape(key)}集 · {"已完成" if item["status"]=="complete" else "待修复"}</h2><p>{html.escape(item.get("error", ""))}</p><p>{links}</p></section>')
    content='<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>分轨长图</title><style>body{max-width:1000px;margin:24px auto;padding:16px;font:16px/1.8 system-ui;background:#f3f6fa;color:#243047}section{background:white;padding:16px;margin:12px 0}a{display:inline-block;margin:8px;color:#2563eb}</style><h1>分轨长图交付</h1>'+''.join(rows)
    from .subtitle_workbench import atomic_text
    atomic_text(root/'index.html',content)


def _valid_file(root,item,stop=lambda:False):
    try:return _digest(media_path(root,item['path']),stop)==item['sha256']
    except (OSError,ValueError,KeyError):return False


@contextlib.contextmanager
def _export_lock(root):
    import psutil
    path=root/'.export.lock';owner=json.dumps(dict(pid=os.getpid(),created=psutil.Process().create_time(),nonce=uuid.uuid4().hex))
    for attempt in range(2):
        try:
            descriptor=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            with os.fdopen(descriptor,'w',encoding='utf-8') as stream:stream.write(owner)
            break
        except FileExistsError:
            try:
                previous=path.read_text(encoding='utf-8');record=json.loads(previous)
                try:alive=abs(psutil.Process(record['pid']).create_time()-record['created'])<.1
                except psutil.NoSuchProcess:alive=False
                except psutil.AccessDenied:alive=True
                if alive or attempt:raise ValueError('此作品已有分轨导出运行，请等待其结束或停止后重试')
                if path.read_text(encoding='utf-8')==previous:path.unlink()
            except (OSError,KeyError,json.JSONDecodeError) as error:
                raise ValueError(f'分轨导出锁无法读取，请检查 {path}：{error}') from error
    try:yield
    finally:
        try:
            if path.read_text(encoding='utf-8')==owner:path.unlink()
        except OSError:pass


def export_rails(out, **options):
    out=Path(out).resolve()
    if not out.is_dir():raise ValueError('请选择现有作品输出目录')
    root=out/'分轨长图';root.mkdir(exist_ok=True)
    with _export_lock(root):return _export_rails(out,**options)


def current_delivery_files(out):
    """Only current verified pages enter proof packages; older generations stay local."""
    root=Path(out)/'分轨长图';manifest=root/'分轨清单.json'
    if not manifest.is_file():return [],[]
    data=json.loads(manifest.read_text(encoding='utf-8'));files=[manifest];issues=[]
    if (root/'index.html').is_file():files.append(root/'index.html')
    for number,item in data.get('episodes',{}).items():
        if item.get('status')!='complete':
            issues.append(f'第{number}集分轨未完成：'+str(item.get('error','')));continue
        for page in item.get('files',[]):
            if _valid_file(root,page):files.append(media_path(root,page['path']))
            else:issues.append(f'第{number}集分轨图片缺失或摘要变化：'+str(page.get('path','')))
    return files,issues

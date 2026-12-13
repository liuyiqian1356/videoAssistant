"""Independent, deterministic visual planning; no proprietary R50 runtime/code.

One decode/encode and one AAC encode per video. Segment decisions affect visuals,
not independent audio tempos. A single integer-frame clock governs both tracks.
"""
from __future__ import annotations
from ..process_utils import managed_run
import dataclasses
import hashlib
import json
import math
import random
import subprocess
import time
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np
from ..media_tools import executable
from ..process_utils import hidden_process_options
from ..project_store import write_json

VERSION='adaptive-visual-2'


def digest(path,stop=lambda:False,log=lambda _:None):
    from .processor import ProcessingCancelled
    path=Path(path);before=path.stat();h=hashlib.sha256();last=time.monotonic();count=0
    with path.open('rb') as stream:
        while block:=stream.read(4*1024*1024):
            if stop():raise ProcessingCancelled()
            h.update(block);count+=len(block)
            if time.monotonic()-last>15:log(f'去重计划：正在校验源文件 {count/1024**2:.0f} MB');last=time.monotonic()
    after=path.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise ValueError('校验期间视频发生变化，请重试')
    return h.hexdigest()


def frame(source,at,stop):
    from .processor import ProcessingCancelled
    if stop():raise ProcessingCancelled()
    result=managed_run([executable('ffmpeg'),'-v','error','-nostdin','-ss',f'{at:.6f}',
        '-i',str(source),'-frames:v','1','-vf','scale=320:320:force_original_aspect_ratio=decrease',
        '-vcodec','mjpeg','-threads','1','-f','image2pipe','-'],capture_output=True,timeout=10,**hidden_process_options())
    if stop():raise ProcessingCancelled()
    if result.returncode:raise RuntimeError('抽帧失败：'+result.stderr.decode('utf-8','replace')[-1200:])
    image=cv2.imdecode(np.frombuffer(result.stdout,np.uint8),cv2.IMREAD_COLOR)
    if image is None:raise ValueError('抽帧未得到有效画面')
    return image


def features(source,head,duration,stop,log):
    values=[]
    for fraction in (.15,.5,.85):
        try:
            image=frame(source,head+duration*fraction,stop);gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
            values.append(dict(light=float(np.median(gray)),spread=float(np.percentile(gray,95)-np.percentile(gray,5)),
                saturation=float(np.median(cv2.cvtColor(image,cv2.COLOR_BGR2HSV)[:,:,1]))))
        except (OSError,subprocess.SubprocessError,ValueError,RuntimeError) as error:log('去重内容采样未完成，使用保守参数：'+str(error))
    # Uncertain or flat sources get reduced variations; sampled values do not assert scene semantics.
    return dict(samples=len(values),light=float(np.median([v['light'] for v in values])) if values else 128,
        spread=float(np.median([v['spread'] for v in values])) if values else 0,
        saturation=float(np.median([v['saturation'] for v in values])) if values else 0)


def clock(info,settings,duration):
    try:fps=Fraction(settings.fps or info.get('frame_rate','30/1'))
    except (ValueError,ZeroDivisionError,TypeError):fps=Fraction(30)
    if not 1<=fps<=120:fps=Fraction(30)
    frames=max(1,round(duration/settings.speed*float(fps)))
    seconds=float(Fraction(frames,1)/fps)
    return dict(fps=str(fps),frames=frames,seconds=seconds,audioSamples=round(seconds*48000),sampleRate=48000)


def prepare(source,info,settings,mode,directory,stop,log,*,source_digest=None):
    from .processor import DEEP
    source=Path(source);sha=source_digest or digest(source,stop,log)
    runtime=Path(executable('ffmpeg'));runtime_id=[str(runtime.resolve()),runtime.stat().st_size,runtime.stat().st_mtime_ns] if runtime.is_file() else [str(runtime)]
    identity=dict(version=VERSION,source=sha,mode=mode,settings=dataclasses.asdict(settings),runtime=runtime_id)
    if info.get('retime'):identity['retimePlanHash']=info['retime']['planHash']
    key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    folder=Path(directory)/'.dedup-cache'/key[:24];folder.mkdir(parents=True,exist_ok=True);path=folder/'plan.json'
    if path.is_file():
        try:
            plan=json.loads(path.read_text(encoding='utf-8'))
            checksum=plan.pop('planHash',None)
            if plan.get('identity')==identity and plan.get('key')==key and checksum==hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest():
                plan['planHash']=checksum
                log(f'自适应去重：复用已冻结计划（{len(plan["segments"])} 段）');return plan,folder
        except (ValueError,KeyError,TypeError):pass
    duration=(info.get('video_duration') or info['duration'])-settings.trim_head-settings.trim_tail
    sampled=features(source,settings.trim_head,duration,stop,log)
    strength=1 if mode==DEEP else .45
    if sampled['samples']<2 or sampled['spread']<30:strength*=.4
    # Never amplify harshly exposed or nearly monochrome footage.
    if sampled['light']<35 or sampled['light']>220:strength*=.65
    rng=random.Random(int(key[:16],16));segments=[];start=0
    while start<duration:
        from .processor import ProcessingCancelled
        if stop():raise ProcessingCancelled()
        if len(segments)>=20000:raise ValueError('视频过长，去重计划超过20000段，请先分割视频')
        end=min(duration,start+rng.uniform(10,15) if mode==DEEP else start+rng.uniform(16,24))
        if duration-end<1:end=duration
        segments.append(dict(start=round(start,6),end=round(end,6),
            contrast=round(min(1.2,max(.8,settings.contrast*(1+rng.uniform(.006,.035)*strength))),6),
            saturation=round(min(1.2,max(.8,settings.saturation*(1+rng.uniform(-.015,.045)*strength))),6),
            brightness=round(min(.1,max(-.1,settings.brightness+rng.uniform(-.007,.007)*strength)),6)))
        start=end
    try:aspect=Fraction(info.get('sample_aspect_ratio','1:1').replace(':','/'))
    except (ValueError,ZeroDivisionError,AttributeError):aspect=Fraction(1)
    if aspect<=0:aspect=Fraction(1)
    crop=max(settings.crop_percent,2.5*strength)
    crop=min(10,crop)
    plan=dict(key=key,identity=identity,engine=VERSION,sourceName=source.name,sourceSHA256=sha,
        duration=duration,trimHead=settings.trim_head,speed=settings.speed,clock=clock(info,settings,duration),
        sampleAspectRatio=str(aspect),cropPercent=crop,panAmplitude=.24*strength,panPeriod=round(rng.uniform(23,37),6),phase=round(rng.uniform(0,math.tau),6),
        features=sampled,segments=segments)
    if info.get('retime'):plan['sourceTimeMap']=info['retime']
    plan['planHash']=hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()
    write_json(path,plan);log(f'自适应去重：冻结 {len(segments)} 段计划，取景裁边 {crop:.2f}%，统一 {plan["clock"]["fps"]} fps / 48 kHz 音画时钟')
    return plan,folder


def filters(plan,settings,width,height,static_filters):
    """Short command argv; arbitrarily long schedules live in a filter script."""
    head=[v for v in static_filters if v.startswith(('bwdif','hqdn3d'))]
    tail=[v for v in static_filters if v.startswith(('unsharp','noise'))]
    cw=max(2,int(width*(1-plan['cropPercent']/100)/2)*2);ch=max(2,int(height*(1-plan['cropPercent']/100)/2)*2)
    # Slow, bounded movement inside the existing crop: no rotation, stretching or black edge exposure.
    amp=plan['panAmplitude'];period=plan['panPeriod'];phase=plan['phase']
    commands=[]
    for index,segment in enumerate(plan['segments']):
        previous=plan['segments'][max(0,index-1)]
        for step in range(1,7) if index else (6,):
            blend=(1-math.cos(math.pi*step/6))/2
            values={k:previous[k]+(segment[k]-previous[k])*blend for k in ('contrast','saturation','brightness')}
            at=segment['start']+(.15*step if index else 0)
            commands.append(f"{at:.6f} eq@adaptive contrast {values['contrast']:.6f},eq@adaptive saturation {values['saturation']:.6f},eq@adaptive brightness {values['brightness']:.6f};")
    first=plan['segments'][0];timing=plan['clock']
    return ['setpts=PTS-STARTPTS',*head,"sendcmd=c='"+' '.join(commands)+"'",
        f"crop={cw}:{ch}:x='(iw-ow)*(0.5+{amp}*sin(t*2*PI/{period}+{phase}))':y='(ih-oh)*(0.5+{amp*.5}*sin(t*2*PI/{period*1.3}+{phase}))'",
        f'scale={width//2*2}:{height//2*2}:flags=lanczos',
        f"eq@adaptive=brightness={first['brightness']}:contrast={first['contrast']}:saturation={first['saturation']}:gamma={settings.gamma}",
        *tail,f'setpts=(PTS-STARTPTS)/{settings.speed}',f'fps={timing["fps"]}',
        'tpad=stop_mode=clone:stop_duration=1',f'trim=end_frame={timing["frames"]}',
        f'setpts=N/({timing["fps"]}*TB)', f'setsar={plan["sampleAspectRatio"]}']


def assess(source,output,plan,stop,log):
    """Time-aligned diagnostics, not platform similarity or semantic lip-sync verification."""
    samples=[];errors=[]
    for index,fraction in enumerate((.15,.5,.85),1):
        log(f'去重结果校验：正在核对第 {index}/3 组源画面和成片')
        output_at=plan['clock']['seconds']*fraction
        source_at=plan['trimHead']+min(plan['duration']-.01,output_at*plan['speed'])
        if plan.get('sourceTimeMap'):
            from ..smart_retime import source_at as original_time
            source_at=plan['trimHead']+original_time(plan['sourceTimeMap'],max(0,source_at-plan['trimHead']))
        try:
            a=frame(source,source_at,stop);b=frame(output,output_at,stop)
            a=cv2.cvtColor(a,cv2.COLOR_BGR2GRAY);b=cv2.cvtColor(b,cv2.COLOR_BGR2GRAY)
            b=cv2.resize(b,(a.shape[1],a.shape[0]),interpolation=cv2.INTER_AREA)
            def phash(image):
                values=cv2.dct(cv2.resize(image,(32,32)).astype(np.float32))[:8,:8]
                return values>np.median(values)
            # Report recognisable content similarity; don't chase hash differences by damaging footage.
            mean_a=float(a.mean());mean_b=float(b.mean());std_a=float(a.std())
            sharp_a=float(cv2.Laplacian(a,cv2.CV_32F).var());sharp_b=float(cv2.Laplacian(b,cv2.CV_32F).var())
            samples.append(dict(outputSeconds=round(output_at,3),sourceSeconds=round(source_at,3),
                phashDistance=int(np.count_nonzero(phash(a)!=phash(b))),lumaDifference=round(abs(mean_a-mean_b),3),
                detailRatio=round(sharp_b/max(1,sharp_a),3),sourceSpread=round(std_a,3),
                blackOutput=bool(mean_b<5 and mean_a>30 and std_a>15)))
        except (OSError,subprocess.SubprocessError,ValueError,RuntimeError) as error:errors.append(str(error))
    # Blocking only obvious damage. Sharpness and pHash remain advisory, since cropping/denoising change both.
    failures=[]
    if sum(row['blackOutput'] for row in samples)>=2:failures.append('多个对齐采样画面异常变黑')
    if len(samples)>=2 and np.median([row['lumaDifference'] for row in samples])>48:failures.append('整体亮度偏移过大')
    similarity=round(float(np.mean([row['phashDistance'] for row in samples])),3) if samples else None
    result=dict(samples=samples,samplingErrors=errors,meanPhashDistance=similarity,qualityFailures=failures,
        interpretation='时间对齐后的本地抽帧诊断；感知哈希仍可能判相似，不能代表平台检测结果或真实口型同步检查')
    if similarity is not None:log(f'自适应去重校验：{len(samples)} 组对齐画面，平均pHash距离 {similarity:.2f}/64；本地画面仍相似' if similarity<=8 else f'自适应去重校验：{len(samples)} 组对齐画面，平均pHash距离 {similarity:.2f}/64（仅本地诊断）')
    if errors:log('去重抽帧诊断未完整执行：'+'；'.join(errors)[:1000])
    return result


_FILTER_OPTIONS={}

def filter_file_option(ffmpeg):
    path=Path(ffmpeg);key=(str(path.resolve()),path.stat().st_mtime_ns if path.is_file() else 0)
    if key not in _FILTER_OPTIONS:
        import re
        result=managed_run([str(ffmpeg),'-version'],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=10,**hidden_process_options())
        match=re.search(r'ffmpeg version (?:n)?(\d+)',result.stdout)
        # Generic option-file loading arrived with FFmpeg 7; old builds use the dedicated switch.
        if match:_FILTER_OPTIONS[key]='-/filter:v' if int(match[1])>=7 else '-filter_script:v'
        else:
            import tempfile
            with tempfile.TemporaryDirectory(prefix='dedup-filter-probe-') as folder:
                script=Path(folder)/'filter.txt';script.write_text('null',encoding='utf-8')
                for option in ('-/filter:v','-filter_script:v'):
                    probe=managed_run([str(ffmpeg),'-v','error','-f','lavfi','-i','color=s=16x16:d=0.1','-frames:v','1',option,str(script),'-f','null','-'],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=10,**hidden_process_options())
                    if not probe.returncode:_FILTER_OPTIONS[key]=option;break
                else:raise RuntimeError('当前FFmpeg不支持滤镜计划文件：'+probe.stderr[-1200:])
    return _FILTER_OPTIONS[key]

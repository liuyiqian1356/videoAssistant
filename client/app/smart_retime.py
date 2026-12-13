"""Conservative dialogue-protected cuts, composed into the final encode once.

Only the intersection of verified audio silence and transcript-free gaps can be
cut. This does not infer whether a silent visual action is narratively redundant.
"""
from __future__ import annotations
from .process_utils import managed_popen
import dataclasses
import hashlib
import json
import math
import re
import subprocess
import tempfile
import time
from fractions import Fraction
from pathlib import Path

from .media_tools import executable
from .process_utils import hidden_process_options
from .project_store import write_json

VERSION='dialogue-silence-v1'


def merged(ranges):
    result=[]
    for start,end in sorted(ranges):
        if end<=start:continue
        if result and start<=result[-1][1]:result[-1][1]=max(result[-1][1],end)
        else:result.append([start,end])
    return result


def plan(duration,fps,speech,silences,*,maximum=8.0):
    if not math.isfinite(duration) or duration<.5:raise ValueError('智能重切的视频时长无效')
    rate=Fraction(str(fps)).limit_denominator(1001000)
    if not 1<=rate<=240:raise ValueError('智能重切无法确认有效帧率')
    raw=[]
    for start,end in speech:
        if not all(math.isfinite(x) for x in (start,end)) or not 0<=start<end<=duration+.2:raise ValueError('转写台词时间轴无效，未执行重切')
        raw.append([start,min(end,duration)])
    raw=merged(raw);coverage=sum(b-a for a,b in raw)/duration
    total_frames=int(duration*rate);cuts=[]
    result=dict(version=VERSION,fps=str(rate),duration=duration,speechCoverage=coverage,cuts=cuts,
                reason='无可安全裁剪的静音停顿',ranges=[[0,total_frames]],frames=total_frames,seconds=float(total_frames/rate))
    if not .4<=coverage<=1:
        result['reason']='台词覆盖率低于40%，保留完整画面以保护可能漏识别的对白';return result
    protected=merged([[max(0,a-.3),min(duration,b+.4)] for a,b in raw])
    candidates=[]
    for a,b in silences:
        if not all(math.isfinite(v) for v in (a,b)):raise ValueError('静音检测返回无效时间')
        a=max(0,a);b=min(duration,b)
        if b-a<.8:continue
        parts=[[a+.25,b-.25]]
        for p,q in protected:
            next_parts=[]
            for x,y in parts:
                if q<=x or p>=y:next_parts.append([x,y])
                else:
                    if x<p:next_parts.append([x,p])
                    if q<y:next_parts.append([q,y])
            parts=next_parts
        for x,y in parts:
            # Keep opening/closing shots, gap edges, and at least 0.5 seconds.
            x=max(.5,x);y=min(duration-.5,y)
            if y-x>=.3:candidates.append([x,y])
    budget=min(float(maximum),duration*.05)
    for a,b in sorted(merged(candidates),key=lambda v:v[1]-v[0],reverse=True):
        length=min(b-a,1.5,budget)
        if length<.25 or len(cuts)>=64:break
        middle=(a+b)/2
        start=math.ceil((middle-length/2)*rate);end=math.floor((middle+length/2)*rate)
        if end>start:
            cuts.append([start,end]);budget-=float((end-start)/rate)
    cuts.sort();ranges=[];cursor=0
    for a,b in cuts:
        if a>cursor:ranges.append([cursor,a])
        cursor=b
    if cursor<total_frames:ranges.append([cursor,total_frames])
    result.update(ranges=ranges,frames=sum(b-a for a,b in ranges))
    result['seconds']=float(result['frames']/rate)
    if cuts:result['reason']=f'计划裁剪{len(cuts)}处已确认静音停顿，合计{duration-result["seconds"]:.2f}秒'
    return result


def detect_silences(source,duration,stop,log):
    from .dedup.processor import ProcessingCancelled
    with tempfile.TemporaryFile(mode='w+t',encoding='utf-8',errors='replace') as output:
        command=[executable('ffmpeg'),'-hide_banner','-nostdin','-i',str(source),'-vn','-af','silencedetect=noise=-38dB:d=0.8','-f','null','-']
        process=managed_popen(command,stdout=subprocess.DEVNULL,stderr=output,**hidden_process_options())
        began=last=time.monotonic()
        try:
            while process.poll() is None:
                if stop():raise ProcessingCancelled()
                if time.monotonic()-began>max(90,duration*2):raise RuntimeError('智能重切静音检测超时')
                if time.monotonic()-last>15:log(f'智能重切：仍在检测静音，已等待{int(time.monotonic()-began)}秒');last=time.monotonic()
                time.sleep(.1)
        finally:
            if process.poll() is None:
                process.terminate()
                try:process.wait(timeout=3)
                except subprocess.TimeoutExpired:process.kill();process.wait()
        output.seek(0);text=output.read()
        if process.returncode:raise RuntimeError('智能重切静音检测失败：'+text[-2000:])
    starts=[];ranges=[]
    for match in re.finditer(r'silence_(start|end):\s*([\d.]+)',text):
        kind,value=match.group(1),float(match.group(2))
        if kind=='start':starts.append(value)
        elif starts:ranges.append([starts.pop(0),value])
    if starts:ranges.append([starts[0],duration])
    return ranges


def prepare(source,directory,info,settings,stop,log):
    from .dedup.adaptive import digest
    from .dedup.processor import ProcessingCancelled
    from .storyboard.transcript import transcribe
    state=Path(source).stat();sha=digest(source,stop,log)
    identity=dict(version=VERSION,sourceSHA256=sha,model=settings.retime_whisper_model,
                  maximum=settings.retime_max_cut_seconds,head=settings.trim_head,tail=settings.trim_tail,
                  frameRate=info['frame_rate'])
    key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    path=Path(directory)/'.retime-cache'/key/'plan.json'
    if path.is_file():
        try:
            saved=json.loads(path.read_text(encoding='utf-8'));checksum=saved.pop('planHash',None)
            if saved.get('identity')==identity and checksum==hashlib.sha256(json.dumps(saved,sort_keys=True).encode()).hexdigest():
                saved['planHash']=checksum;log('智能重切：复用已冻结的对白保护计划');return saved
        except (ValueError,TypeError,KeyError):pass
    duration=info.get('video_duration') or info['duration'];head=settings.trim_head;end=duration-settings.trim_tail
    if not info['has_audio'] or abs(info.get('video_start',0)-info.get('audio_start',0))>.12:
        cues=[];silences=[];log('智能重切：无音轨或源音画起点不一致，保留完整画面')
    else:
        log('智能重切：正在读取本地台词时间轴，仅裁剪对白以外的已确认静音区间')
        cues=transcribe(source,model_size=settings.retime_whisper_model,on_progress=log,should_stop=stop)
        silences=detect_silences(source,duration,stop,log)
    speech=[[max(head,float(c.start))-head,min(end,float(c.end))-head] for c in cues if float(c.end)>head and float(c.start)<end]
    silence=[[max(head,a)-head,min(end,b)-head] for a,b in silences if b>head and a<end]
    result=plan(end-head,info['frame_rate'],speech,silence,maximum=settings.retime_max_cut_seconds)
    result.update(identity=identity,key=key,trimHead=head,sourceName=Path(source).name)
    if stop():raise ProcessingCancelled()
    current=Path(source).stat()
    if (state.st_size,state.st_mtime_ns)!=(current.st_size,current.st_mtime_ns):raise RuntimeError('智能重切分析期间原视频发生变化')
    result['planHash']=hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()
    write_json(path,result);log('智能重切：'+result['reason']);return result


def graph(plan,video_filters,audio_filters):
    """Filter script only: identical cuts to video frames and PCM audio samples."""
    count=len(plan['ranges']);rate=Fraction(plan['fps']);parts=[]
    parts.append(f'[0:v:0]setpts=PTS-STARTPTS,fps={rate},split={count}'+''.join(f'[vs{i}]' for i in range(count)))
    parts.append(f'[0:a:0]asetpts=PTS-STARTPTS,aresample=48000:first_pts=0,asplit={count}'+''.join(f'[as{i}]' for i in range(count)))
    for i,(start,end) in enumerate(plan['ranges']):
        parts.append(f'[vs{i}]trim=start_frame={start}:end_frame={end},setpts=N/({rate}*TB)[v{i}]')
        samples=round((end-start)*48000/rate)
        parts.append(f'[as{i}]atrim=start_sample={round(start*48000/rate)}:end_sample={round(end*48000/rate)},asetpts=PTS-STARTPTS,apad,atrim=end_sample={samples},asetpts=N/SR/TB[a{i}]')
    parts.append(''.join(f'[v{i}][a{i}]' for i in range(count))+f'concat=n={count}:v=1:a=1[rv][ra]')
    parts.append('[rv]'+','.join(video_filters)+'[retimeVideo]')
    parts.append('[ra]'+audio_filters+'[retimeAudio]')
    return ';\n'.join(parts)


def source_at(plan,seconds):
    rate=Fraction(plan['fps']);cursor=0.0
    for start,end in plan['ranges']:
        length=float((end-start)/rate)
        if seconds<cursor+length:return float(start/rate)+seconds-cursor
        cursor+=length
    return float(plan['ranges'][-1][1]/rate)

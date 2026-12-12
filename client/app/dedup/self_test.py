"""Run portable dedup through the actual frozen application, with no activation/API request."""
import dataclasses
import json
from pathlib import Path
from . import backend
from .processor import SMART,DEEP,PRESETS,process_video,probe,validate_av_timeline,ProcessingCancelled


def run(source,folder):
    root=Path(folder)/'中文 空格 #去重';root.mkdir(parents=True,exist_ok=True)
    report=dict(backend=backend.describe(),outputs=[])
    for mode,strategy in ((SMART,'fixed'),(SMART,'adaptive'),(DEEP,'adaptive')):
        settings=dataclasses.replace(PRESETS[mode],dedup_strategy=strategy,auto_quality=False,encoder_mode='auto' if strategy=='fixed' else 'cpu',encoder_preset='fast')
        logs=[]
        target=process_video(source,root,mode,settings,filename=f'{mode}-{strategy}.mp4',on_log=logs.append)
        metadata=probe(target);validate_av_timeline(metadata)
        if metadata['bit_rate']<4_000_000:raise RuntimeError('冻结程序去重输出码率不足4Mbps')
        entry=dict(mode=mode,strategy=strategy,metadata=metadata,encoderLog=logs)
        if strategy=='adaptive':
            receipt=json.loads(target.with_suffix('.dedup-report.json').read_text(encoding='utf-8'))
            if receipt['backend']['nativeR50'] or receipt['backend']['engine']!='ffmpeg':raise RuntimeError('冻结程序后端识别错误')
            if metadata['frame_count']!=receipt['clock']['frames']:raise RuntimeError('冻结程序输出帧数不符')
            original=target.stat().st_mtime_ns
            process_video(source,root,mode,settings,filename=target.name)
            if target.stat().st_mtime_ns!=original:raise RuntimeError('冻结程序未复用已校验成片')
            entry['resumeVerified']=True
        report['outputs'].append(entry)
    existing=target.read_bytes()
    try:process_video(source,root,DEEP,settings,lambda:True,filename=target.name)
    except ProcessingCancelled:pass
    else:raise RuntimeError('冻结程序取消未生效')
    if target.read_bytes()!=existing:raise RuntimeError('取消损坏已有成片')
    report['cancelPreservesOutput']=True
    return report

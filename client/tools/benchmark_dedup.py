"""Reproducible fixed/adaptive comparison on the same original time range."""
import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.dedup import adaptive
from app.dedup.processor import SMART,DEEP,PRESETS,process_video,probe,validate_av_timeline


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('source',type=Path);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--seconds',type=float,default=20)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    info=probe(args.source);seconds=min(args.seconds,info.get('video_duration') or info['duration']);rows=[]
    for mode,label in ((SMART,'smart'),(DEEP,'deep')):
        for strategy in ('fixed','adaptive'):
            settings=dataclasses.replace(PRESETS[mode],dedup_strategy=strategy,trim_tail=max(0,(info.get('video_duration') or info['duration'])-seconds),auto_quality=False,encoder_mode='cpu',encoder_preset='fast')
            start=time.monotonic();target=process_video(args.source,args.output,mode,settings,filename=f'{label}-{strategy}.mp4',on_log=lambda message:print(message,flush=True))
            metadata=probe(target);validate_av_timeline(metadata)
            if strategy=='adaptive':diagnostics=json.loads(target.with_suffix('.dedup-report.json').read_text(encoding='utf-8'))['diagnostics']
            else:diagnostics=adaptive.assess(args.source,target,dict(trimHead=0,duration=seconds,speed=settings.speed,clock=dict(seconds=metadata['duration'])),lambda:False,lambda message:print(message,flush=True))
            rows.append(dict(mode=mode,strategy=strategy,file=target.name,secondsElapsed=round(time.monotonic()-start,3),metadata=metadata,diagnostics=diagnostics))
            (args.output/'comparison.json').write_text(json.dumps(dict(source=args.source.name,sourceSeconds=seconds,results=rows,scope='本地固定参数与自适应策略同源对比，不代表第三方平台检测结果'),ensure_ascii=False,indent=2),encoding='utf-8')
    print('Comparison saved:',args.output/'comparison.json',flush=True)

if __name__=='__main__':main()

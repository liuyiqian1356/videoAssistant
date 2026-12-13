"""Episode delivery naming and the four upload limits supplied by the user."""
from __future__ import annotations
import datetime,json,math,re,unicodedata
from pathlib import Path

MAX_BYTES=500_000_000
MIN_BPS=4_000_000
MIN_SECONDS=60


def normalized_title(title):
    title=unicodedata.normalize('NFC',str(title)).strip()
    while title and not title[0].isalnum():title=title[1:]
    while title and not title[-1].isalnum():title=title[:-1]
    title=''.join('_' if c in '\\/:*?"<>|' or ord(c)<32 else c for c in title)
    return title or '未命名作品'


def episode_stem(title,number):
    if isinstance(number,bool) or not isinstance(number,int) or number<1:raise ValueError('集号必须为正整数')
    return f'{normalized_title(title)} - 第{number}集'


def episode_number(filename):
    match=re.fullmatch(r'.+?\s*-\s*第([1-9]\d*)集\.mp4',Path(filename).name,re.I)
    return int(match[1]) if match else None


def rename_episode(path,title,number,journal=None):
    """Migrate only an explicitly selected generated output; never overwrite a collision."""
    path=Path(path);target=path.with_name(episode_stem(title,number)+'.mp4')
    if path==target:return path
    if target.exists():raise FileExistsError(f'规范文件名已被占用：{target.name}；请先核对同名文件，未覆盖任何成片')
    markers=[(path.with_suffix(suffix),target.with_suffix(suffix)) for suffix in
             ('.dedup-report.json','.smart-retime.json','.subtitle-report.json')]
    for marker,new_marker in markers:
        if marker.is_file() and new_marker.exists():raise FileExistsError(f'规范文件的处理记录已存在：{new_marker.name}，未覆盖')
    path.rename(target)
    for marker,new_marker in markers:
        if marker.is_file():marker.rename(new_marker)
    if journal is not None:
        old,new=str(path.resolve()),str(target.resolve())
        def replace(value):
            if isinstance(value,str):return new if value==old else value
            if isinstance(value,list):
                for i,v in enumerate(value):value[i]=replace(v)
                return value
            if isinstance(value,dict):
                for k,v in list(value.items()):value[k]=replace(v)
                return value
            return value
        with journal.lock:
            journal.data=replace(journal.data);journal.save()
    return target


def inspect_episode(path,title,number,*,metadata=None):
    path=Path(path);issues=[];expected=episode_stem(title,number)+'.mp4'
    row=dict(episode=number,file=path.name,expectedName=expected,issues=issues,passed=False)
    if path.name!=expected:issues.append(f'文件名不规范：应为“{expected}”（连字符两侧各一个半角空格，集号不补零）')
    if str(title)!=normalized_title(title):issues.append('剧名首尾含特殊符号或非法文件名字符，请确保填报剧名与规范文件名一致')
    try:
        row['bytes']=size=path.stat().st_size
        if size>MAX_BYTES:issues.append(f'文件超过500 MB：{size/1e6:.3f} MB（{size}字节）；请缩短每段时长，不能靠降低到4 Mbps以下来压缩')
        if metadata is None:
            from .dedup.processor import probe
            metadata=probe(path)
        duration=float(metadata.get('video_duration') or metadata.get('duration') or 0)
        width,height=int(metadata.get('width',0)),int(metadata.get('height',0))
        rate=int(metadata.get('bit_rate',0) or 0)
        row.update(duration=duration,width=width,height=height,videoBitrate=rate)
        if not math.isfinite(duration) or duration<MIN_SECONDS:
            issues.append(f'视频时长不足60秒：{duration:.3f}秒；建议合并相邻集，或检查裁剪、倍速设置，不自动填充黑帧')
        if width<720 or height<1280:
            issues.append(f'分辨率未达到截图所列720×1280：实测{width}×{height}；放大分辨率不会恢复原片已丢失细节，横屏素材需确认平台要求')
        if rate<MIN_BPS:
            issues.append(f'视频流码率不足4 Mbps：实测{rate/1e6:.6f} Mbps' if rate else '无法读取视频流码率，不能判为合格（不使用含音频的总码率替代）')
        if size>MAX_BYTES and duration>0:
            limit=math.floor(duration*MAX_BYTES/size*.95)
            row['suggestedMaxSegmentSeconds']=limit
            for i,reason in enumerate(issues):
                if reason.startswith('文件超过500 MB'):
                    issues[i]+=f'；按当前成片体积估算，建议每段不超过{limit//60}分{limit%60:02d}秒（已预留5%余量）'
    except Exception as error:
        from .dedup.processor import ProcessingCancelled
        if isinstance(error,ProcessingCancelled):raise
        detail=getattr(error,'stderr','') or ''
        if isinstance(detail,bytes):detail=detail.decode('utf-8','replace')
        issues.append(f'无法完成成片检查：{type(error).__name__}：{error}'+('；'+detail.strip()[-1500:] if detail else ''))
    row['passed']=not issues
    return row


def audit_outputs(out,title,rows,log=lambda *_:None,should_stop=lambda:False):
    from .project_store import write_json
    from .dedup.processor import ProcessingCancelled
    out=Path(out);results=[]
    for number,path in rows:
        if should_stop():raise ProcessingCancelled()
        row=inspect_episode(path,title,number);results.append(row)
        log('delivery',f'成片提审检查：{row["file"]} — '+('通过（命名、大小、分辨率、视频码率、时长）' if row['passed'] else '不合格；'+'；'.join(row['issues'])))
    report=dict(schema=1,title=title,createdAt=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        rules=dict(filename='剧名 - 第N集.mp4',maxBytes=MAX_BYTES,minWidth=720,minHeight=1280,minVideoBitrate=MIN_BPS,minSeconds=MIN_SECONDS),
        passed=bool(results) and all(r['passed'] for r in results),episodes=results)
    write_json(out/'成片提审检查.json',report)
    lines=[f'剧名：{title}','命名：剧名 - 第N集.mp4；大小≤500 MB；分辨率≥720×1280；视频流码率≥4 Mbps；时长≥60秒。','本检查依据用户提供的截图；不代表平台内容审核通过。','']
    for row in results:
        lines.append(f'第{row["episode"]}集 {row["file"]}：'+('通过' if row['passed'] else '不合格'))
        lines.extend('  - '+reason for reason in row['issues'])
    if not results:lines.append('本次无已完成且可检查的成片，请先查看视频输出／分段任务失败原因。')
    text=out/'成片提审检查.txt';pending=text.with_suffix('.txt.writing');pending.write_text('\n'.join(lines),encoding='utf-8');pending.replace(text)
    return report


def journal_final_rows(journal):
    """A segmented drama's master and failed/stale episode files are not deliverables."""
    steps=journal.data.get('steps',{})
    full=steps.get('video:full-series-segments')
    if full is not None:
        if full.get('status')!='complete':return []
        return list(enumerate([Path(p) for p in full.get('pieces') or ([full['video']] if full.get('video') else [])],1))
    return sorted((int(s['number']),Path(s['target'])) for s in steps.values()
                  if s.get('kind')=='video' and s.get('status')=='complete' and s.get('number') and s.get('target'))

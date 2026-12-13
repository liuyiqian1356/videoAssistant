"""Review and archive existing deliverables without modifying media or inventing paperwork."""
from __future__ import annotations
import datetime
import hashlib
import html
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote
from .dedup.processor import ProcessingCancelled
from .proof_package import clean,verify_proof


def inspect_materials(folder,include_videos=True):
    root=Path(folder).resolve()
    if not root.is_dir():raise ValueError('请选择作品输出目录')
    files={};issues=[]
    def add(path,category):
        path=Path(path);resolved=path.resolve()
        if path.is_symlink() or not resolved.is_relative_to(root):raise ValueError('报审素材路径超出作品目录或为符号链接：'+path.name)
        path=resolved
        if not path.is_file():issues.append('素材缺失：'+str(path.relative_to(root)));return
        relative=path.relative_to(root).as_posix();stat=path.stat()
        files[relative]=dict(path=relative,category=category,bytes=stat.st_size,mtimeNs=stat.st_mtime_ns)
    journal_path=root/'.delivery-state.json';journal={}
    if journal_path.is_file():journal=json.loads(journal_path.read_text(encoding='utf-8'))
    steps=journal.get('steps',{})
    final_segments=steps.get('video:full-series-segments')
    if final_segments:
        videos=[]
        if final_segments.get('status')=='complete':
            videos=final_segments.get('pieces') or [final_segments.get('video')]
            videos=[Path(p) for p in videos if p]
            videos=[p if p.is_absolute() else root/p for p in videos]
        else:issues.append('整剧分段尚未成功，未将合并母片当作最终分集视频')
    else:
        videos=sorted(p for p in root.glob('*.mp4') if p.name!='工程演示视频.mp4')
        video_steps=[step for step in steps.values() if step.get('kind')=='video' and step.get('number') is not None]
        current_numbers={int(step['number']) for step in video_steps if step.get('status')=='complete'}
        if video_steps:
            selected=[]
            for step in video_steps:
                if step.get('status')!='complete':continue
                target=step.get('target')
                if target:
                    path=Path(target);selected.append(path if path.is_absolute() else root/path)
                else:
                    from .video_requirements import episode_number
                    selected.extend(p for p in videos if episode_number(p.name)==int(step['number']))
            videos=list(dict.fromkeys(selected))
    if include_videos:
        for path in videos:add(path,'成片')
    patterns={
        '作品资料':['简介.txt','集数.txt','成片提审检查.json','成片提审检查.txt'],
        '封面':['海报.jpg','海报.jpeg','海报.png'],
        '分镜材料':['*_分镜分析.docx','AI分镜_*.md'],
        '制作证明':['制作证明包.zip','AI制作证明_*.png','工程演示视频.mp4'],
    }
    for category,globs in patterns.items():
        for pattern in globs:
            for path in sorted(root.glob(pattern)):add(path,category)
    from .demo_video import current_workbench_files
    try:
        for path in current_workbench_files(root,include_videos):
            if path.relative_to(root).as_posix() not in files:add(path,'制作证明')
    except (OSError,ValueError,TypeError) as error:issues.append('HTML工作台清单不可读：'+str(error))
    reports=sorted(root.glob('成本配置_*.png'));marker=root/'.cost-report-state.json'
    if marker.is_file():
        state=json.loads(marker.read_text(encoding='utf-8'));reports=[root/state['file']] if state.get('file') else reports[-1:]
    for path in reports[-1:]:add(path,'成本报告')
    for path in sorted(root.glob('*_成本配置报告.docx')):add(path,'成本报告')
    for directory in ('AI分镜工程图','工程图输出'):
        for path in sorted((root/directory).glob('*.png')):add(path,'分镜材料')
    from .rail_delivery import current_delivery_files
    try:
        rail_files,rail_issues=current_delivery_files(root)
        for path in rail_files:add(path,'分镜材料')
        issues.extend(rail_issues)
    except (OSError,ValueError,TypeError) as error:issues.append('分轨清单不可读：'+str(error))
    categories={row['category'] for row in files.values()}
    for category in ('作品资料','封面','成本报告','分镜材料','制作证明'):
        if category not in categories:issues.append('未找到'+category)
    for name in ('简介.txt','集数.txt'):
        if name not in files:issues.append('缺少作品资料：'+name)
    if not videos:issues.append('未找到已完成的分集成片')
    elif not include_videos:issues.append('按本次选择未归档成片，仅打包其他报审材料')
    profile=journal.get('request',{}).get('report_profile')
    if isinstance(profile,dict):
        for key,label in [('institution','报审机构'),('investment_wan','总投资额'),('actor_pay_percent','演员总片酬占比'),('signatory','签署人')]:
            if not str(profile.get(key,'')).strip():issues.append('本次报告资料未填写：'+label)
        if profile.get('_error'):issues.append('本次报告资料错误：'+str(profile['_error']))
    from .video_requirements import inspect_episode,episode_number
    title=journal.get('request',{}).get('title') or root.name
    video_checks=[]
    for index,path in enumerate(videos,1):
        row=inspect_episode(path,title,episode_number(path.name) or index)
        video_checks.append(row)
        issues.extend(path.name+'：'+reason for reason in row['issues'])
    failures=[dict(label=s.get('label',key),error=clean(s.get('error',''))[:1200]) for key,s in steps.items() if s.get('status')=='failed']
    issues.extend('任务未完成：'+s['label']+' — '+s['error'] for s in failures)
    return dict(schema=1,title=root.name,createdAt=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                includeVideos=bool(include_videos),videoCount=len(videos),videoChecks=video_checks,files=list(files.values()),issues=list(dict.fromkeys(issues)),
                totalBytes=sum(row['bytes'] for row in files.values()),checksScope='文件、任务记录、成片命名及截图所列大小/分辨率/视频码率/时长检查；不代表平台内容审核通过')


def build_submission(folder,include_videos=True,should_stop=lambda:False,log=lambda *_:None,progress=lambda *_:None):
    root=Path(folder).resolve();report=inspect_materials(root,include_videos)
    if not report['files']:raise ValueError('没有可打包的交付文件，请先生成作品交付内容')
    if should_stop():raise ProcessingCancelled()
    required=report['totalBytes']+max(64*1024*1024,int(report['totalBytes']*.02))
    free=shutil.disk_usage(root).free
    if free<required:raise ValueError(f'报审包磁盘空间不足：预计需要 {required/1024**3:.2f} GB，当前剩余 {free/1024**3:.2f} GB；可取消勾选成片后重试')
    target=root/'报审材料包.zip'
    esc=lambda v:html.escape(str(v),quote=True)
    href=lambda value:esc(quote(str(value),safe='/'))
    page='<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>报审材料清单</title><style>body{max-width:1050px;margin:30px auto;padding:16px;font:16px/1.8 system-ui;color:#243047}table{width:100%;border-collapse:collapse}td,th{padding:8px;text-align:left;border-bottom:1px solid #ddd}a{overflow-wrap:anywhere;color:#2563eb}</style>'
    page+='<h1>'+esc(report['title'])+' · 报审材料</h1><p>'+esc(report['checksScope'])+'</p><h2>检查提示</h2><ul>'
    page+=''.join('<li>'+esc(text)+'</li>' for text in report['issues']) or '<li>未发现已记录的缺失项。</li>'
    page+='</ul><h2>交付清单</h2><table><tr><th>类别</th><th>文件</th><th>大小</th></tr>'
    for row in report['files']:page+='<tr><td>'+esc(row['category'])+'</td><td><a href="交付文件/'+href(row['path'])+'">'+esc(row['path'])+'</a></td><td>'+f'{row["bytes"]/1024**2:.2f} MB'+'</td></tr>'
    page+='</table>'
    content={'index.html':page.encode('utf-8'),'报审检查.json':json.dumps(report,ensure_ascii=False,indent=2).encode('utf-8'),
             'README.txt':'请先完整解压后打开index.html复核清单及缺项。成片按最终分集收录，源视频、临时素材及模型配置不打包。大于4GB时ZIP使用标准ZIP64格式。制作证明包需再解压后查看其中索引。manifest.json和SHA256SUMS.txt包含逐文件哈希。'.encode('utf-8')}
    manifest=[];total=max(1,report['totalBytes']);written=0
    with tempfile.TemporaryDirectory(prefix='.submission-',dir=root) as temporary:
        staged=Path(temporary)/'submission.zip'
        with zipfile.ZipFile(staged,'w',allowZip64=True) as archive:
            for name,data in content.items():
                archive.writestr(name,data,compress_type=zipfile.ZIP_DEFLATED)
                manifest.append(dict(path=name,bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),kind='material_check'))
            for row in report['files']:
                path=root/row['path'];before=path.stat()
                if before.st_size!=row['bytes'] or before.st_mtime_ns!=row['mtimeNs']:raise ValueError('检查后文件已变化，请重试：'+row['path'])
                name='交付文件/'+row['path'];digest=hashlib.sha256()
                # MP4/JPG/ZIP already compress well; storing avoids wasting CPU on large dramas.
                with path.open('rb') as source,archive.open(name,'w',force_zip64=row['bytes']>=zipfile.ZIP64_LIMIT) as dest:
                    while block:=source.read(4*1024*1024):
                        if should_stop():raise ProcessingCancelled()
                        dest.write(block);digest.update(block);written+=len(block)
                        progress('报审打包 · '+row['path'],min(90,int(written/total*90)))
                after=path.stat()
                if before.st_size!=after.st_size or before.st_mtime_ns!=after.st_mtime_ns:raise ValueError('打包期间文件已变化，请重试：'+row['path'])
                manifest.append(dict(path=name,bytes=after.st_size,sha256=digest.hexdigest(),kind=row['category']))
            archive.writestr('manifest.json',json.dumps(dict(schema=1,files=manifest),ensure_ascii=False,indent=2).encode('utf-8'))
            archive.writestr('SHA256SUMS.txt',''.join(f'{row["sha256"]}  {row["path"]}\n' for row in manifest).encode('utf-8'))
        progress('报审打包 · 校验ZIP与文件哈希',95);verify_proof(staged,should_stop)
        if should_stop():raise ProcessingCancelled()
        staged.replace(target)
    for issue in report['issues']:log('delivery','报审检查提示：'+issue)
    log('delivery',f'报审材料包已交付：{target.name}（{len(report["files"])} 个交付文件，{len(report["issues"])} 项检查提示，CRC与哈希校验通过）')
    progress('报审材料包已完成',100);return target

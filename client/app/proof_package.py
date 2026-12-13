"""Self-contained evidence from actual delivery files, with verified hashes and edits."""
from __future__ import annotations
import csv
import datetime
import hashlib
import html
import io
import json
import re
import tempfile
import zipfile
from pathlib import Path

from .branding import APP_NAME, APP_VERSION
from .dedup.processor import ProcessingCancelled
from .project_store import load_project

SENSITIVE=re.compile(r'(api.?key|authorization|password|secret|access.?token|refresh.?token|license.?key)',re.I)


def clean(value):
    if isinstance(value,dict):return {k:clean(v) for k,v in value.items() if not SENSITIVE.search(k)}
    if isinstance(value,list):return [clean(v) for v in value]
    if isinstance(value,str):
        value=re.sub(r'\bsk-[A-Za-z0-9_-]{8,}', '[REDACTED]', value)
        value=re.sub(r'(?i)Bearer\s+[A-Za-z0-9_.-]{8,}', 'Bearer [REDACTED]', value)
        return re.sub(r'(?i)(api[_ -]?key|access[_ -]?token|password)\s*[:=]\s*[\"\']?[^\s,;\"\']+',r'\1=[REDACTED]',value)
    return value


def _csv(rows):
    stream=io.StringIO(newline='');writer=csv.writer(stream)
    for row in rows:
        writer.writerow(["'"+str(v) if str(v).lstrip().startswith(('=','+','-','@')) else v for v in row])
    return ('\ufeff'+stream.getvalue()).encode('utf-8')


def _hash_stream(stream,stop):
    digest=hashlib.sha256()
    while block:=stream.read(1024*1024):
        if stop():raise ProcessingCancelled()
        digest.update(block)
    return digest.hexdigest()


def build_proof(out,title=None,should_stop=lambda:False,log=lambda *_:None,progress=lambda *_:None):
    out=Path(out).resolve()
    if not out.is_dir():raise ValueError('请选择现有作品输出目录')
    title=title or out.name
    root,episodes=load_project(out)
    asset_file=out/'AI资产库/assets.json'
    assets=json.loads(asset_file.read_text(encoding='utf-8')) if asset_file.is_file() else {'assets':[],'references':[]}
    if not episodes and not assets.get('assets'):raise ValueError('尚无分镜或资产记录，请先生成工程内容后再导出证明包')
    files={};skipped=[]
    def add(path,kind):
        path=Path(path)
        if path.is_symlink():raise ValueError('证明素材不能是符号链接：'+path.name)
        path=path.resolve()
        if not path.is_relative_to(out) or path.is_symlink():
            raise ValueError('证明素材路径超出作品目录：'+path.name)
        relative=path.relative_to(out).as_posix()
        if not path.is_file():
            skipped.append({'file':relative,'reason':'素材缺失，保留项目记录但未归档此文件','kind':kind})
            return False
        if path.suffix.lower() not in ('.jpg','.jpeg','.png','.webp','.mp4','.docx','.txt','.md'):
            raise ValueError('证明素材类型不支持：'+path.name)
        if path.stat().st_size>100*1024*1024:
            skipped.append({'file':relative,'reason':'超过100MB，归档仅记录文件摘要','kind':kind})
            return False
        files[relative]=(path,kind)
        return True
    def include(root,relative,kind=None):
        root=Path(root).resolve();raw=root/relative;path=raw.resolve()
        if not path.is_relative_to(root) or raw.is_symlink():raise ValueError('证明素材路径超出项目目录或为符号链接')
        return path if add(raw,kind or ('original_excerpt' if path.suffix.lower()=='.mp4' else 'source_reference_frame')) else None
    snapshot=[];rows=[['集数','分镜','开始秒','结束秒','描述','提示词','状态','模型','人工编辑']]
    for e in episodes:
        shots=[]
        for s in e.get('shots',[]):
            a=s.get('analysis',{});route=s.get('analysisRoute',{})
            item=dict(index=s.get('index'),startMs=s.get('startMs'),endMs=s.get('endMs'),analysis=clean(a),
                analysisStatus=s.get('analysisStatus','unknown'),analysisRoute={k:route.get(k,'') for k in ('source','provider','model','host')},
                assetIds=s.get('assetIds',[]),promptEdited=bool(s.get('promptEdited')),promptUpdatedAt=s.get('promptUpdatedAt',''))
            for key in ('previewPath','framePath','clipPath'):
                if s.get(key):
                    p=include(root,s[key])
                    if p:item[key]='files/'+p.relative_to(out).as_posix()
            item['referencePaths']=[]
            for relative in s.get('referencePaths',[]):
                p=include(root,relative,'source_reference_frame')
                if p:item['referencePaths'].append('files/'+p.relative_to(out).as_posix())
            shots.append(item)
            rows.append([e.get('episode'),s.get('index'),s.get('startMs',0)/1000,s.get('endMs',0)/1000,
                a.get('shot_summary',''),a.get('prompt',''),s.get('analysisStatus','unknown'),route.get('model',''),bool(s.get('promptEdited'))])
        snapshot.append(dict(episode=e.get('episode'),sourceName=Path(e.get('sourcePath','')).name,
            sourceFingerprint=e.get('sourceFingerprint',''),fingerprintAlgorithm='sha256 as recorded by workbench; source not embedded',shots=shots))
    portable_assets=[]
    for entry in assets.get('assets',[])+assets.get('references',[]):
        item={k:entry.get(k,'') for k in ('id','name','kind','description','status','origin','referenceIds','generationContract','generationHistory','verificationRoute','verificationFeedback','episode','shot') if k in entry}
        if entry.get('imagePath'):
            path=include(out,entry['imagePath'],'ai_asset' if entry.get('status')=='complete' and entry.get('origin')!='uploaded' else 'uploaded_reference')
            if path:item['imagePath']='files/'+path.relative_to(out).as_posix()
            else:item['mediaStatus']='missing_or_omitted'
        portable_assets.append(clean(item))
    patterns=['成片提审检查.txt','简介.txt','集数.txt','AI分镜_*.md','海报.jpg','成本配置_*.png','AI制作证明_*.png','工程演示视频.mp4','*_分镜分析.docx','*_成本配置报告.docx']
    for pattern in patterns:
        paths=list(out.glob(pattern))
        if pattern=='成本配置_*.png' and paths:
            marker=out/'.cost-report-state.json'
            state=json.loads(marker.read_text(encoding='utf-8')) if marker.is_file() else {}
            selected=out/state.get('file',sorted(paths)[-1].name)
            paths=[selected]
        for path in paths:add(path,'delivery')
    for directory in ('AI分镜工程图','工程图输出'):
        for path in (out/directory).glob('*.png'):add(path,'engineering_image')
    from .rail_delivery import current_delivery_files
    try:
        rail_files,rail_issues=current_delivery_files(out)
        for path in rail_files:add(path,'rail_delivery')
        skipped.extend(dict(path='分轨长图',reason=reason) for reason in rail_issues)
    except (OSError,ValueError,TypeError) as error:skipped.append(dict(path='分轨长图',reason='分轨清单不可读：'+str(error)))
    failures=[];report_profile={}
    state=out/'.delivery-state.json'
    if state.is_file():
        data=json.loads(state.read_text(encoding='utf-8'))
        report_profile={k:v for k,v in data.get('request',{}).get('report_profile',{}).items() if k in ('institution','signatory','signatory_role','investment_wan','actor_pay_percent','report_date')} if isinstance(data.get('request',{}).get('report_profile'),dict) else {}
        failures=[dict(step=k,label=v.get('label',''),status=v.get('status'),error=clean(v.get('error',''))[:1200])
                  for k,v in data.get('steps',{}).items() if v.get('status')=='failed' and v.get('kind')!='proof-package']
    metadata=clean(dict(schema=1,product=APP_NAME,version=APP_VERSION,title=title,
        createdAt=datetime.datetime.now(datetime.timezone.utc).isoformat(),episodes=snapshot,assets=portable_assets,
        reportProfile=report_profile,incompleteSteps=failures,omissions=skipped,mediaOrigin='原片片段与参考帧来自导入视频；AI模型仅生成已标记的分析、提示词和图片。'))
    if not files and not snapshot:raise ValueError('没有可归档的实际素材')
    material_rows=[['资产ID','名称','类别','状态','来源','图片']]+[[a.get(k,'') for k in ('id','name','kind','status','origin','imagePath')] for a in portable_assets]
    def escaped(value):return html.escape(str(value),quote=True)
    summary='<h1>'+escaped(title)+' · 制作证明</h1><p>'+escaped(metadata['mediaOrigin'])+'</p>'
    summary+=f'<p>{len(snapshot)} 集，{sum(len(e["shots"]) for e in snapshot)} 个分镜，{len(portable_assets)} 条资产/参考记录，未完成步骤 {len(failures)} 项。</p>'
    summary+='<nav><a href="#episodes">剧集与分镜</a> · <a href="#assets">资产与参考</a> · <a href="#deliveries">实际交付</a> · <a href="#pending">未完成项</a></nav>'
    summary+='<p>结构化数据：<a href="project.json">项目快照</a> · <a href="shots.csv">分镜提示词</a> · <a href="assets.csv">资产列表</a> · <a href="manifest.json">文件校验清单</a></p><h2 id="episodes">剧集与分镜</h2>'
    for e in snapshot:
        summary+=f'<h3>第{escaped(e["episode"])}集 · {escaped(e["sourceName"])}</h3>'
        for s in e['shots']:
            summary+=f'<section><h4>分镜{escaped(s["index"])} · {s["startMs"]/1000:.2f}–{s["endMs"]/1000:.2f}秒 · {escaped(s["analysisStatus"])}</h4>'
            images=list(dict.fromkeys([s[k] for k in ('previewPath','framePath') if s.get(k)]+s.get('referencePaths',[])))
            for image in images:summary+='<a href="'+escaped(image)+'"><img loading="lazy" src="'+escaped(image)+'" alt="原片参考帧"></a>'
            if s.get('clipPath'):summary+='<p><a href="'+escaped(s['clipPath'])+'">播放原片分镜片段</a></p>'
            analysis=s['analysis'];route=s['analysisRoute']
            if analysis.get('shot_summary'):summary+='<p>'+escaped(analysis['shot_summary'])+'</p>'
            summary+='<pre>'+escaped(analysis.get('prompt') or '未生成提示词')+'</pre>'
            summary+='<small>模型：'+escaped(' · '.join(str(route[k]) for k in ('source','provider','model','host') if route.get(k)))
            summary+='；人工编辑：'+('是' if s['promptEdited'] else '否')+'；关联资产：'+escaped('、'.join(map(str,s['assetIds'])) or '无')+'</small></section>'
    summary+='<h2 id="assets">资产与参考</h2>'
    for a in portable_assets:
        summary+='<section><h3>'+escaped(a.get('name') or a.get('id') or '未命名资产')+'</h3><p>状态：'+escaped(a.get('status','未知'))+'；来源：'+escaped(a.get('origin','未知'))+'</p>'
        if a.get('imagePath'):summary+='<a href="'+escaped(a['imagePath'])+'"><img loading="lazy" src="'+escaped(a['imagePath'])+'" alt="资产或参考图"></a>'
        summary+='<p>'+escaped(a.get('description',''))+'</p>'
        if a.get('verificationFeedback'):summary+='<pre>'+escaped(a['verificationFeedback'])+'</pre>'
        summary+='</section>'
    if not portable_assets:summary+='<p>本次没有资产记录。</p>'
    summary+='<h2 id="deliveries">实际交付文件</h2><ul>'
    for relative,(_,kind) in sorted(files.items()):
        if kind in ('delivery','engineering_image'):summary+='<li><a href="files/'+escaped(relative)+'">'+escaped(relative)+'</a></li>'
    summary+='</ul><h2 id="pending">未完成项与未归档素材</h2>'
    for step in failures:summary+='<section class="warning"><strong>'+escaped(step['label'])+'</strong><pre>'+escaped(step['error'])+'</pre></section>'
    for omission in skipped:summary+='<p>'+escaped(omission['file'])+'：'+escaped(omission['reason'])+'</p>'
    if not failures and not skipped:summary+='<p>无已记录的未完成项或省略素材。</p>'
    summary='<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+escaped(title)+' · 制作证明</title><style>body{max-width:1100px;margin:28px auto;padding:0 18px;font:16px/1.7 system-ui;color:#243047;background:#f5f7fb}section{border:1px solid #dce3ee;border-radius:12px;background:white;padding:18px;margin:12px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere}img{max-width:280px;width:100%;max-height:230px;object-fit:contain;margin:6px}a{color:#235acc;overflow-wrap:anywhere}.warning{border-color:#dc9352}small{color:#536780}</style>'+summary
    content={'project.json':json.dumps(metadata,ensure_ascii=False,indent=2).encode(),
        'shots.csv':_csv(clean(rows)),'assets.csv':_csv(clean(material_rows)),'index.html':summary.encode('utf-8'),
        'README.txt':'先打开index.html。manifest.json逐文件列出SHA-256；SHA256SUMS.txt可用于复核。原片预览不表示原视频由AI生成。ZIP是完整归档，平台上传时按其格式及大小要求选择视频或截图。'.encode()}
    target=out/'制作证明包.zip'
    with tempfile.TemporaryDirectory(prefix='.proof-',dir=out) as tempdir:
        stage=Path(tempdir)/'proof.zip';manifest=[]
        with zipfile.ZipFile(stage,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=3) as archive:
            for name,data in content.items():
                archive.writestr(name,data);manifest.append(dict(path=name,bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),kind='structured_evidence'))
            for index,(relative,(path,kind)) in enumerate(sorted(files.items()),1):
                if should_stop():raise ProcessingCancelled()
                progress(f'证明包 · 归档 {index}/{len(files)}',int(index/max(1,len(files))*90))
                before=path.stat();name='files/'+relative
                with path.open('rb') as source,archive.open(name,'w') as dest:
                    digest=hashlib.sha256()
                    while block:=source.read(1024*1024):
                        if should_stop():raise ProcessingCancelled()
                        digest.update(block);dest.write(block)
                after=path.stat()
                if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise ValueError('归档期间素材发生变化，请重试：'+relative)
                manifest.append(dict(path=name,bytes=before.st_size,sha256=digest.hexdigest(),kind=kind))
            for omitted in skipped:
                if omitted['reason'].startswith('超过100MB'):
                    with (out/omitted['file']).open('rb') as stream:omitted['sha256']=_hash_stream(stream,should_stop)
            archive.writestr('manifest.json',json.dumps(dict(schema=1,files=manifest,omissions=skipped),ensure_ascii=False,indent=2).encode())
            archive.writestr('SHA256SUMS.txt',''.join(f'{e["sha256"]}  {e["path"]}\n' for e in manifest).encode())
        verify_proof(stage,should_stop)
        if should_stop():raise ProcessingCancelled()
        stage.replace(target)
    if skipped:log('delivery',f'证明包有 {len(skipped)} 项素材缺失或超出大小限制，原因已写入索引页和清单，其他内容已保留')
    log('delivery',f'结构化证明包已交付：{target.name}（{len(manifest)} 个文件，哈希和CRC校验通过；未完成项 {len(failures)}）')
    progress('证明包 · 已完成',100)
    return target


def verify_proof(path,should_stop=lambda:False):
    with zipfile.ZipFile(path) as archive:
        names=archive.namelist()
        if len(names)!=len(set(names)):raise ValueError('证明包存在重复条目')
        for name in names:
            if '\\' in name or name.startswith('/') or '..' in Path(name).parts:raise ValueError('证明包路径不安全')
        manifest=json.loads(archive.read('manifest.json'))
        entries=manifest['files']
        if len({e['path'] for e in entries})!=len(entries):raise ValueError('证明包清单存在重复条目')
        expected={e['path'] for e in entries}|{'manifest.json','SHA256SUMS.txt'}
        sums=''.join(f'{e["sha256"]}  {e["path"]}\n' for e in entries).encode()
        if archive.read('SHA256SUMS.txt')!=sums:raise ValueError('证明包哈希文本清单不一致')
        if set(names)!=expected:raise ValueError('证明包文件清单不完整')
        for entry in manifest['files']:
            if archive.getinfo(entry['path']).file_size!=entry['bytes']:raise ValueError('证明包大小校验失败：'+entry['path'])
            with archive.open(entry['path']) as stream:
                if _hash_stream(stream,should_stop)!=entry['sha256']:raise ValueError('证明包哈希校验失败：'+entry['path'])
    return True

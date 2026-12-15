"""Automatic, source-backed project walkthrough, rendered locally over CDP."""
from pathlib import Path
import json
import tempfile
import shutil

from .storyboard import workbench
from .storyboard.ffmpeg_tools import cut_clip
from .dedup.processor import ProcessingCancelled, probe


def build_tour(episodes, *, source_playback=False):
    # A complete walkthrough of every module, with bounded representative playback.
    usable = [i for i,e in enumerate(episodes) if e.get('shots') and not e.get('error')]
    selected = list(dict.fromkeys([usable[0], usable[len(usable)//2], usable[-1]])) if usable else []
    steps = [dict(kind='overview', seconds=5), dict(kind='assets', seconds=8),
             dict(kind='episodes', seconds=4), dict(kind='scripts', seconds=6)]
    for i in selected:
        steps.extend([dict(kind='info',episode=i,seconds=4),dict(kind='flow',episode=i,seconds=5)])
        for j,shot in enumerate(episodes[i]['shots'][:2]):
            steps.append(dict(kind='prompt',episode=i,shot=j,seconds=4))
            if shot.get('clipPath') or (source_playback and episodes[i].get('sourcePath')):
                steps.append(dict(kind='clip',episode=i,shot=j,seconds=min(4,(shot['endMs']-shot['startMs'])/1000)))
    steps.append(dict(kind='finish', seconds=3))
    start = 0
    for step in steps:
        step['start'] = start
        start += step['seconds']
    return steps, start


def export_workbench(out, title, videos, should_stop, log, progress):
    return export_demo(out,title,videos,should_stop,log,progress,record_video=False)


def export_demo(out, title, videos, should_stop, log, progress, *, record_video=True):
    from .ai_storyboard.routing import vision_client
    from .browser_capture import serve_directory, record_page, capture_png
    out = Path(out)
    if not videos:
        raise RuntimeError('工作台缺少可用剧集')
    root = out / '.delivery-cache' / 'demo-project'
    root.mkdir(parents=True,exist_ok=True)
    client = None
    try:
        client = vision_client()
    except Exception as error:
        log('delivery',f'工程演示视觉模型不可用，仅展示实际关键帧和已生成资料 — {error}')
    episodes = []
    # Every episode remains interactive; only the MP4 tour uses representatives.
    for number, video in enumerate(videos,1):
        if should_stop():
            raise ProcessingCancelled()
        video = Path(video)
        progress(f'工程演示 · 准备第{number}集',None)
        try:
            episode = prepare_episode(out,root,number,video,client,log,should_stop, title=title, clips=record_video and number in {1,(len(videos)//2)+1,len(videos)})
            episodes.append(episode)
        except ProcessingCancelled:
            raise
        except Exception as error:
            log('delivery',f'工作台第{number}集准备失败 — {type(error).__name__}：{error}；保留失败原因，继续其他集')
            episodes.append(dict(episode=number,sourcePath=video.name,shots=[],durationMs=0,error=f'{type(error).__name__}：{error}'))
    missing=[f'第{e["episode"]}集分镜{s["index"]}' for e in episodes for s in e['shots'][:2] if not s.get('analysis',{}).get('prompt','').strip()]
    if missing:
        log('delivery','工作台部分镜头缺少AI提示词，页面按实际状态标注，不伪造生成记录：'+'、'.join(missing))
    steps, duration = build_tour(episodes,source_playback=not record_video)
    data = dict(title=title, episodes=episodes, steps=steps, duration=duration,
                episodeList=[dict(number=i,name=Path(p).name) for i,p in enumerate(videos,1)])
    data['assets'] = stage_assets(out, root, episodes)
    data['scriptFiles'] = [dict(name=p.name, text=p.read_text(encoding='utf-8',errors='replace'))
                           for p in sorted(out.glob('AI分镜_*.md')) if p.is_file()]
    data['clipOrigin'] = '视频来自原片或处理成片。分镜提示词与画面分析由 AI 根据视频整理。资产按设定图、上传参考或分镜参考帧标注。'
    page = publish_workbench(out,root,data,videos,should_stop,log)
    if not record_video:
        return page
    if not any(e.get("shots") for e in episodes):
        raise RuntimeError("没有可用分镜，无法录制制作演示；HTML已保留，各集失败原因见页面和日志")
    target = out/'工程演示视频.mp4'
    log('delivery',f'工程演示视频：自动录制约 {duration:.0f} 秒，共 {len(episodes)} 集，选取首／中／末集代表分镜，覆盖全部展示模块')
    with serve_directory(out) as base:
        from urllib.parse import quote
        audio_segments=[dict(path=root/episodes[s['episode']]['shots'][s['shot']]['clipPath'],
                             start=s['start'],seconds=s['seconds']) for s in steps if s['kind']=='clip']
        record_page(base+'/'+quote(page.name),target,duration,should_stop,
                    lambda value: progress('工程演示 · 自动录制',value),audio_segments=audio_segments)
    log('delivery',f'工程演示视频已交付：{target.name}（{target.stat().st_size/1_000_000:.2f} MB，单文件不超过10 MB）')
    # Screenshots are optional proof attachments; a screenshot failure must not discard the video.
    with serve_directory(out) as base:
        for kind,name in [('assets','AI制作证明_资产列表.png'),('scripts','AI制作证明_剧本分镜.png')]:
            try:
                image=out/name
                if not capture_png(base+'/'+quote(page.name)+'?proof='+kind,image,should_stop,ready='window.proofReady === true'):
                    raise RuntimeError('截图未完成')
                if image.stat().st_size>10_000_000:
                    image.unlink();raise RuntimeError('截图超过10 MB')
                log('delivery',f'制作证明截图已交付：{name}')
            except ProcessingCancelled:
                raise
            except Exception as error:
                log('delivery',f'制作证明可选截图未完成（{kind}），证明视频已保留 — {error}')
    return target


def prepare_episode(out,root,number,video,client,log,should_stop,*,title="",clips=True):
    from .delivery_repair import load_analysis, save_analysis
    from .storyboard.pipeline import analyze_video
    saved = root / f'episode-{number:04d}.json'
    engineering = out / 'AI分镜工程图' / saved.name
    cached = out / '.delivery-cache' / f'analysis-{number:04d}.json'
    candidates=sorted((p for p in (saved,engineering) if p.is_file()),key=lambda p:p.stat().st_mtime_ns,reverse=True)
    previous=None;origin=root
    for candidate in candidates:
        try:
            previous=json.loads(candidate.read_text(encoding='utf-8'));origin=candidate.parent;break
        except (OSError,ValueError):continue
    import hashlib, copy
    with video.open('rb') as stream:
        fingerprint=hashlib.file_digest(stream,'sha256').hexdigest()
    if previous and previous.get('sourceFingerprint')==fingerprint and previous.get('layoutVersion')==2:
        episode=copy.deepcopy(previous)
        for shot in episode['shots']:
            for field in ('previewPath','referencePaths'):
                values=shot.get(field,[]) if field=='referencePaths' else [shot.get(field,'')]
                for relative in values:
                    if not relative:continue
                    from .project_store import media_path
                    source=media_path(origin,relative);destination=root/relative
                    if source!=destination.resolve():
                        destination.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,destination)
        from .project_store import apply_edits
        apply_edits(episode,out)
        if any('screenText' not in shot for shot in episode['shots']):
            analysis = None
            try:
                if cached.stat().st_mtime >= video.stat().st_mtime:
                    candidate = load_analysis(cached)
                    if candidate.video_path.resolve() == video.resolve():
                        analysis = candidate
            except (OSError, ValueError, KeyError, TypeError):
                pass
            if analysis is not None:
                for shot in episode['shots']:
                    shot.setdefault('screenText', workbench.screen_text_for_span(
                        analysis.scenes, shot['startMs'], shot['endMs']))
            else:
                from .ocr_rename.engine import extract_text
                from .project_store import media_path
                for shot in episode['shots']:
                    if 'screenText' in shot or not shot.get('previewPath'):
                        continue
                    if should_stop():
                        raise ProcessingCancelled()
                    try:
                        text = extract_text(media_path(root, shot['previewPath']))
                        shot['screenText'] = list(dict.fromkeys(line.strip() for line in text.splitlines() if line.strip()))
                    except Exception as error:
                        log('delivery', f'镜头 {shot["index"]} 的画面文字识别未完成 — {error}')
    else:
        # Only reuse analysis belonging to this exact source.
        analysis = load_analysis(cached) if cached.is_file() else None
        if (analysis is None or analysis.video_path.resolve() != video.resolve()
                or cached.stat().st_mtime < video.stat().st_mtime):
            analysis = analyze_video(video,root/f'frames-{number:04d}',include_transcript=False,
                on_progress=lambda text: log('delivery',f'工程演示：{text}'))
            save_analysis(analysis,cached)
        episode = workbench.export_episode(root,number,video,analysis,client,log,should_stop,
                                            title=title,previous=previous,render=False)
        if episode is None or should_stop():
            raise ProcessingCancelled()
    for shot in (episode['shots'][:2] if clips else []):
        try:
            clip = root / 'clips' / f'episode-{number:04d}-shot-{shot["index"]:02d}-{episode["sourceFingerprint"][:12]}-{shot["startMs"]}-{shot["endMs"]}.mp4'
            clip.parent.mkdir(exist_ok=True)
            valid_clip = False
            if clip.is_file():
                try:
                    valid_clip = abs(probe(clip)['duration']-min(4,(shot['endMs']-shot['startMs'])/1000))<.3
                except Exception:
                    pass
            if not valid_clip:
                with tempfile.TemporaryDirectory(dir=clip.parent) as temporary:
                    staged = Path(temporary)/'clip.mp4'
                    cut_clip(video,staged,shot['startMs']/1000,min(shot['endMs']/1000,shot['startMs']/1000+4))
                    if abs(probe(staged)['duration']-min(4,(shot['endMs']-shot['startMs'])/1000))>.3:
                        raise RuntimeError(f'工程演示片段时长校验失败：第{number}集分镜{shot["index"]}')
                    staged.replace(clip)
            shot['clipPath'] = clip.relative_to(root).as_posix()
        except ProcessingCancelled:
            raise
        except Exception as error:
            shot.pop('clipPath',None)
            log('delivery',f'第{number}集镜头{shot["index"]}片段准备失败 — {type(error).__name__}：{error}；保留分镜资料并继续')
    saved.write_text(json.dumps(episode,ensure_ascii=False),encoding='utf-8')
    return episode


def stage_assets(out, root, episodes):
    """Keep the recorded page self contained, including per-shot reference bindings."""
    from .asset_library import read_catalog
    from .project_store import media_path
    catalog = read_catalog(out)
    copied = {}
    def copy_image(relative):
        if not relative: return ''
        if relative not in copied:
            source = media_path(out, relative)
            import hashlib
            name = hashlib.sha256(relative.encode()).hexdigest()[:24]+source.suffix.lower()
            destination = root/'assets'/name
            destination.parent.mkdir(exist_ok=True)
            shutil.copyfile(source, destination)
            copied[relative] = destination.relative_to(root).as_posix()
        return copied[relative]
    assets = []
    for asset in catalog['assets']:
        if asset.get('status') not in {'complete', 'uploaded'} or not asset.get('imagePath'): continue
        try:
            assets.append(dict(id=asset.get('id',asset['name']), name=asset['name'], kind=asset['kind'], description=asset['description'],
                               status=asset['status'], imagePath=copy_image(asset['imagePath'])))
        except (ValueError,OSError):
            # Missing references are shown as missing, never replaced with an unrelated picture.
            continue
    for episode in episodes:
        for shot in episode['shots']:
            for asset in shot.get('assetReferences', []):
                try: asset['imagePath'] = copy_image(asset.get('imagePath'))
                except (ValueError,OSError): asset.update(imagePath='', status='missing')
    return assets


def publish_workbench(out, root, data, videos, should_stop, log):
    """Publish only portable relative media links; HTML survives an MP4 failure."""
    import copy, hashlib
    from urllib.parse import quote, unquote
    from .project_store import media_path, write_json
    from .storyboard.clean_still import clean_still
    out,root=Path(out).resolve(),Path(root).resolve()
    public=copy.deepcopy(data)
    resources=out/'工作台素材';resources.mkdir(exist_ok=True)
    copied={}
    cleaned = {}
    ocr = None
    reported_ocr_failure = False

    def clean_reference(relative):
        nonlocal ocr, reported_ocr_failure
        if not relative:
            return '', []
        if should_stop():
            raise ProcessingCancelled()
        if relative not in cleaned:
            cleaned[relative] = (relative, [])
            try:
                if ocr is None:
                    from rapidocr import RapidOCR
                    ocr = RapidOCR()
                source = media_path(out, unquote(relative))
                image, words = clean_still(source, ocr)
                if image is not None:
                    from io import BytesIO
                    buffer = BytesIO()
                    image.save(buffer, format='PNG')
                    payload = buffer.getvalue()
                    destination = resources / (hashlib.sha256(payload).hexdigest()[:24] + '-clean.png')
                    if not destination.exists():
                        with tempfile.TemporaryDirectory(dir=resources) as temporary:
                            pending = Path(temporary) / destination.name
                            pending.write_bytes(payload)
                            pending.replace(destination)
                    cleaned[relative] = (quote(destination.relative_to(out).as_posix()), words)
            except Exception as error:
                if not reported_ocr_failure:
                    log('delivery', f'部分工作台参考图去字未完成，保留原图 — {error}')
                    reported_ocr_failure = True
        return cleaned[relative]

    def stage(relative):
        if not relative:return ''
        if relative not in copied:
            if should_stop():raise ProcessingCancelled()
            source=media_path(root,relative)
            # Content addressing prevents stale thumbnails after source/asset repair.
            with source.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
            target=resources/(digest[:24]+source.suffix.lower())
            if not target.exists():shutil.copyfile(source,target)
            copied[relative]=quote(target.relative_to(out).as_posix())
        return copied[relative]
    for asset in public.get('assets',[]):asset['imagePath']=stage(asset.get('imagePath'))
    for episode,video in zip(public['episodes'],videos):
        episode.pop('sourceFile',None);episode.pop('projectRootRelative',None)
        video=Path(video).resolve()
        try:
            if not video.is_file():raise FileNotFoundError(video.name)
            if video.is_relative_to(out):target=video
            else:
                digest=episode.get('sourceFingerprint')
                if not digest:
                    with video.open('rb') as source:digest=hashlib.file_digest(source,'sha256').hexdigest()
                target=resources/digest
                target=target.with_suffix(video.suffix.lower())
                if not target.exists() or target.stat().st_size!=video.stat().st_size:
                    pending=target.with_suffix(target.suffix+'.writing')
                    try:
                        with video.open('rb') as source,pending.open('wb') as dest:
                            while chunk:=source.read(4*1024*1024):
                                if should_stop():raise ProcessingCancelled()
                                dest.write(chunk)
                        pending.replace(target)
                    finally:pending.unlink(missing_ok=True)
            episode['videoPath']=quote(target.relative_to(out).as_posix())
        except (OSError,ValueError) as error:
            episode['videoError']=f'{type(error).__name__}：{error}'
            log('delivery',f'工作台第{episode["episode"]}集成片预览不可用 — {episode["videoError"]}；其他资料继续交付')
        for shot in episode['shots']:
            for field in ('previewPath','clipPath'):
                if shot.get(field):
                    try:shot[field]=stage(shot[field])
                    except (ValueError,OSError) as error:
                        shot.pop(field,None);shot['mediaError']=str(error)
            references = []
            for relative in shot.get('referencePaths', []):
                try:
                    references.append(stage(relative))
                except (ValueError, OSError):
                    references.append('')  # Keep the original frame positions.
            shot['referencePaths'] = references
            if shot.get('screenText'):
                words = list(shot['screenText'])
                if shot.get('previewPath'):
                    shot['previewPath'], detected = clean_reference(shot['previewPath'])
                    words.extend(detected)
                for index, relative in enumerate(references):
                    references[index], detected = clean_reference(relative)
                    words.extend(detected)
                shot['screenText'] = list(dict.fromkeys(words))
            for asset in shot.get('assetReferences',[]):
                try:asset['imagePath']=stage(asset.get('imagePath'))
                except (ValueError,OSError):asset.update(imagePath='',status='missing')
            shot.pop('composition', None)
    template=(Path(__file__).parent/'assets/demo_workbench.html').read_text(encoding='utf-8')
    page=out/'制作工作台.html'
    staged=page.with_suffix('.html.writing')
    staged.write_text(template.replace('__PROJECT_JSON__',json.dumps(public,ensure_ascii=False).replace('<','\\u003c')),encoding='utf-8')
    staged.replace(page)
    write_json(resources/'project.json',public)
    (out/'工作台使用说明.txt').write_text('打开“制作工作台.html”即可离线浏览。请保留同目录的“工作台素材”和各集视频，转发时一起发送整个作品目录。\n页面含资产库、剧本列表、逐集分镜提示词、流程图、成片预览和本集信息。\n点击“一键录屏”后，在浏览器授权框选择当前标签页／窗口。支持的浏览器可勾选标签页音频。录制会自动导览并下载 WebM。\n程序自动交付的“工程演示视频.mp4”无需手动录屏；它展示各模块和首／中／末集代表分镜，并非把整部剧播放一遍。\n在“本集信息”中展开“资料来源”，可查看视频与分镜资料的来源。\n',encoding='utf-8')
    log('delivery',f'HTML工作台已交付：{page.name}（{len(public["episodes"])} 集）')
    return page


def current_workbench_files(out,include_videos=True):
    """Only archive media referenced by the current page, not stale cached exports."""
    from urllib.parse import unquote
    out=Path(out);manifest=out/'工作台素材/project.json'
    if not (out/'制作工作台.html').is_file():return []
    data=json.loads(manifest.read_text(encoding='utf-8'))
    paths={'制作工作台.html','工作台使用说明.txt','工作台素材/project.json'}
    for asset in data.get('assets',[]):
        if asset.get('imagePath'):paths.add(unquote(asset['imagePath']))
    for episode in data.get('episodes',[]):
        if include_videos and episode.get('videoPath'):paths.add(unquote(episode['videoPath']))
        for shot in episode.get('shots',[]):
            for key in ('previewPath','clipPath'):
                if shot.get(key):paths.add(unquote(shot[key]))
            paths.update(unquote(path) for path in shot.get('referencePaths', []) if path)
            for asset in shot.get('assetReferences',[]):
                if asset.get('imagePath'):paths.add(unquote(asset['imagePath']))
    return [out/p for p in sorted(paths)]

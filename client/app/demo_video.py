"""Automatic, source-backed project walkthrough, rendered locally over CDP."""
from pathlib import Path
import json
import tempfile
import shutil

from .storyboard import workbench
from .storyboard.ffmpeg_tools import cut_clip
from .dedup.processor import ProcessingCancelled, probe


def build_tour(episodes):
    steps = [dict(kind='overview', seconds=8), dict(kind='assets', seconds=10),
             dict(kind='episodes', seconds=6), dict(kind='scripts', seconds=8)]
    for i, episode in enumerate(episodes[:3]):
        for j, shot in enumerate(episode['shots'][:2]):
            steps.append(dict(kind='prompt', episode=i, shot=j, seconds=4))
            steps.append(dict(kind='clip', episode=i, shot=j,
                              seconds=min(4,min(4,(shot['endMs']-shot['startMs'])/1000))))
    steps.append(dict(kind='finish', seconds=5))
    start = 0
    for step in steps:
        step['start'] = start
        start += step['seconds']
    return steps, start


def export_demo(out, title, videos, should_stop, log, progress):
    from .delivery_repair import load_analysis, save_analysis
    from .storyboard.pipeline import analyze_video
    from .ai_storyboard.routing import vision_client
    from .browser_capture import serve_directory, record_page, capture_png
    out = Path(out)
    if not videos:
        raise RuntimeError('工程演示视频缺少可用剧集')
    root = out / '.delivery-cache' / 'demo-project'
    root.mkdir(parents=True,exist_ok=True)
    client = None
    try:
        client = vision_client()
    except Exception as error:
        log('delivery',f'工程演示视觉模型不可用，仅展示实际关键帧和已生成资料 — {error}')
    episodes = []
    # The full list is displayed; representative details are limited to 3 episodes.
    for number, video in enumerate(videos[:3],1):
        if should_stop():
            raise ProcessingCancelled()
        video = Path(video)
        progress(f'工程演示 · 准备第{number}集',None)
        cached = out / '.delivery-cache' / f'analysis-{number:04d}.json'
        # Only reuse analysis belonging to this exact source.
        analysis = load_analysis(cached) if cached.is_file() else None
        if (analysis is None or analysis.video_path.resolve() != video.resolve()
                or cached.stat().st_mtime < video.stat().st_mtime):
            analysis = analyze_video(video,root/f'frames-{number:04d}',include_transcript=False,
                on_progress=lambda text: log('delivery',f'工程演示：{text}'))
            save_analysis(analysis,cached)
        saved = root / f'episode-{number:04d}.json'
        engineering = out / 'AI分镜工程图' / saved.name
        previous = json.loads(saved.read_text(encoding='utf-8')) if saved.is_file() else (
            json.loads(engineering.read_text(encoding='utf-8')) if engineering.is_file() else None)
        episode = workbench.export_episode(root,number,video,analysis,client,log,should_stop,
                                            title=title,previous=previous,render=False)
        if episode is None or should_stop():
            raise ProcessingCancelled()
        for shot in episode['shots'][:2]:
            clip = root / 'clips' / f'episode-{number:04d}-shot-{shot["index"]:02d}-{episode["sourceFingerprint"][:12]}.mp4'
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
        saved.write_text(json.dumps(episode,ensure_ascii=False),encoding='utf-8')
        episodes.append(episode)
    missing=[f'第{e["episode"]}集分镜{s["index"]}' for e in episodes for s in e['shots'][:2] if not s.get('analysis',{}).get('prompt','').strip()]
    if missing:
        raise RuntimeError('制作证明缺少实际AI分镜提示词：'+ '、'.join(missing)+'；请先完成或修复视觉分析，不能用空白提示词作为生成证明')
    steps, duration = build_tour(episodes)
    data = dict(title=title, episodes=episodes, steps=steps, duration=duration,
                episodeList=[dict(number=i,name=Path(p).name) for i,p in enumerate(videos,1)])
    data['assets'] = stage_assets(out, root, episodes)
    data['scriptFiles'] = [dict(name=p.name, text=p.read_text(encoding='utf-8',errors='replace')[:30000])
                           for p in sorted(out.glob('AI分镜_*.md')) if p.is_file()]
    data['clipOrigin'] = '原视频片段；提示词和分析由AI生成'
    page = root/'index.html'
    template = (Path(__file__).parent/'assets/demo_workbench.html').read_text(encoding='utf-8')
    page.write_text(template.replace('__PROJECT_JSON__',json.dumps(data,ensure_ascii=False).replace('<','\\u003c')),encoding='utf-8')
    target = out/'工程演示视频.mp4'
    log('delivery',f'工程演示视频：自动录制约 {duration:.0f} 秒，展示前 {len(episodes)} 集代表分镜（无声）')
    with serve_directory(root) as base:
        record_page(base+'/index.html',target,duration,should_stop,
                    lambda value: progress('工程演示 · 自动录制',value))
    log('delivery',f'工程演示视频已交付：{target.name}（{target.stat().st_size/1_000_000:.2f} MB，单文件不超过10 MB）')
    # Screenshots are optional proof attachments; a screenshot failure must not discard the video.
    with serve_directory(root) as base:
        for kind,name in [('assets','AI制作证明_资产列表.png'),('scripts','AI制作证明_剧本分镜.png')]:
            try:
                image=out/name
                if not capture_png(base+'/index.html?proof='+kind,image,should_stop,ready='window.proofReady === true'):
                    raise RuntimeError('截图未完成')
                if image.stat().st_size>10_000_000:
                    image.unlink();raise RuntimeError('截图超过10 MB')
                log('delivery',f'制作证明截图已交付：{name}')
            except ProcessingCancelled:
                raise
            except Exception as error:
                log('delivery',f'制作证明可选截图未完成（{kind}），证明视频已保留 — {error}')
    return target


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
            assets.append(dict(name=asset['name'], kind=asset['kind'], description=asset['description'],
                               status=asset['status'], imagePath=copy_image(asset['imagePath'])))
        except ValueError:
            # Missing references are shown as missing, never replaced with an unrelated picture.
            continue
    for episode in episodes:
        for shot in episode['shots']:
            for asset in shot.get('assetReferences', []):
                try: asset['imagePath'] = copy_image(asset.get('imagePath'))
                except ValueError: asset.update(imagePath='', status='missing')
    return assets

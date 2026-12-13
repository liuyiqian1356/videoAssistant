"""Explicit single-episode reruns. Global prompts and other episode steps stay intact."""
from __future__ import annotations
import dataclasses
import hashlib
import json
import os
from pathlib import Path
import tempfile
from .delivery_repair import Journal, IncompleteDelivery, _json_value, load_analysis, save_analysis, record_episode
from .dedup.processor import VideoSettings, ProcessingCancelled


def _digest(path,stop=lambda:False):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while block:=stream.read(1024*1024):
            if stop():raise ProcessingCancelled()
            digest.update(block)
    return digest.hexdigest()


def episodes(journal):
    """Final segmented episodes take precedence over the full-series mother."""
    from . import works
    data=journal.data;req=data['request'];steps=data['steps'];segmented=bool((req.get('video_settings') or {}).get('merge_full_series'))
    if segmented:
        step=steps.get('video:full-series-segments',{})
        if step.get('status')!='complete':return []
        return [dict(number=i,source=str(Path(p).resolve()),target=str(Path(p).resolve()),segmented=True)
                for i,p in enumerate(step.get('pieces') or ([step['video']] if step.get('video') else []),1)]
    rows={}
    for step in steps.values():
        n=step.get('number');source=step.get('video')
        if not isinstance(n,int) or n<1 or not source or step.get('kind') not in ('video','analysis','engineering','report'):continue
        row=rows.setdefault(n,dict(number=n,source=str(Path(source).resolve()),target=None,segmented=False))
        if step['kind']=='video':
            row['source']=str(Path(source).resolve())
            row['target']=step.get('target') or str(journal.path.parent/(works.episode_stem(req['title'],n)+".mp4"))
    if not rows and req.get('mode') not in works.VIDEO_MODES:
        rows={i:dict(number=i,source=str(p.resolve()),target=None,segmented=False)
              for i,p in enumerate(works.list_videos(Path(req['input_dir'])),1)}
    return [rows[n] for n in sorted(rows)]


def settings_for(journal,row):
    from .works import PRESETS,MODE_NORMAL,MODE_SMART_DEDUP
    override=journal.data.get('episode_overrides',{}).get(str(row['number']),{})
    if override:return override['mode'],VideoSettings(**override['settings'])
    req=journal.data['request'];mode=MODE_NORMAL if row['segmented'] else req['mode']
    if row['segmented']:return mode,VideoSettings(auto_quality=False)
    return mode,VideoSettings(**req['video_settings']) if req.get('video_settings') else PRESETS.get(mode,PRESETS[MODE_SMART_DEDUP])


def validate_options(journal,number,options):
    from . import works
    row=next((r for r in episodes(journal) if r['number']==number),None)
    if row is None:raise ValueError('找不到此集的来源记录；整剧任务请先完成分段')
    if not options.get('video') and not options.get('delivery'):raise ValueError('至少选择视频输出或关联交付')
    if options.get('video') and not row['target']:raise ValueError('该任务没有视频输出，请只选择关联交付')
    mode=options.get('mode') or settings_for(journal,row)[0]
    settings=VideoSettings(**options['settings']) if options.get('settings') else settings_for(journal,row)[1]
    settings.validate()
    if mode not in works.VIDEO_MODES and options.get('video'):raise ValueError('请选择有效的视频处理模式')
    if settings.merge_full_series:raise ValueError('逐集重跑不能再次整剧合并')
    if row['segmented'] and options.get('video'):
        if mode!=works.MODE_NORMAL or settings.speed!=1 or settings.trim_head or settings.trim_tail or settings.dedup_strategy!='fixed':
            raise ValueError('已分段视频仅支持普通转码和画质调整；请保持倍速1、片头/片尾裁剪0、固定参数，避免重复去重变速')
    if (options.get('fresh_vision') or options.get('fresh_analysis')) and not options.get('delivery'):raise ValueError('重新分析需同时选择关联交付')
    return row,mode,settings


def _base_segment(row,out,stop):
    """Keep a verified pre-adjustment copy so repeated tuning does not compound filters."""
    target=Path(row['target']);folder=out/'.delivery-cache'/'episode-inputs';folder.mkdir(parents=True,exist_ok=True)
    cached=folder/f"episode-{row['number']:04d}.mp4";marker=cached.with_suffix('.json');current=_digest(target,stop)
    try:
        data=json.loads(marker.read_text(encoding='utf-8'))
        if cached.is_file() and data['target']==str(target.resolve()) and data['targetSHA']==current and data['sourceSHA']==_digest(cached,stop):return cached
    except (OSError,ValueError,KeyError):pass
    with tempfile.NamedTemporaryFile(dir=folder,suffix='.mp4',delete=False) as stream:
        temporary=Path(stream.name)
        try:
            before=target.stat()
            with target.open('rb') as source:
                while block:=source.read(1024*1024):
                    if stop():raise ProcessingCancelled()
                    stream.write(block)
            stream.flush()
            after=target.stat()
            if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise ValueError('源分段在复制期间变化，请重试')
        except BaseException:
            stream.close();temporary.unlink(missing_ok=True);raise
    try:os.replace(temporary,cached)
    finally:temporary.unlink(missing_ok=True)
    marker.write_text(json.dumps(dict(target=str(target.resolve()),targetSHA=current,sourceSHA=_digest(cached,stop))),encoding='utf-8')
    return cached


def _save_plan(journal,plan,error=''):
    journal.record(f"episode-rerun:{plan['number']}",'episode-rerun',f"第{plan['number']}集独立重跑",
                   error=error,number=plan['number'],plan=plan)


def start_episode(journal,number,options,log,stop=lambda:False,progress=lambda *_:None):
    row,mode,settings=validate_options(journal,number,options)
    if stop():raise ProcessingCancelled()
    source=Path(row['source'])
    if options.get('video') and row['segmented']:source=_base_segment(row,journal.path.parent,stop)
    if not source.is_file():raise ValueError(f'此集源视频不存在：{source}')
    plan=dict(number=number,row=row,source=str(source.resolve()),sourceSHA=_digest(source,stop),options=dict(options,mode=mode,settings=_json_value(settings)),stages={})
    # Record an explicit requested rerun before any model/encoder work, so a crash
    # leaves a repairable operation instead of silently disappearing.
    _save_plan(journal,plan,'独立重跑尚未完成')
    return _run_plan(journal,plan,log,stop,progress)


def repair_episode(journal,key,step,log,stop=lambda:False,progress=lambda *_:None):
    plan=step.get('plan')
    if not isinstance(plan,dict):raise ValueError('逐集重跑缺少参数快照，请重新选择此集')
    if plan.get('prepareBase'):
        source=_base_segment(plan['row'],journal.path.parent,stop)
        plan.update(source=str(source.resolve()),sourceSHA=_digest(source,stop),prepareBase=False)
        _save_plan(journal,plan,'等待恢复逐集画质参数')
    return _run_plan(journal,plan,log,stop,progress)


def _run_plan(journal,plan,log,stop,progress):
    from . import works
    from .task_center import request_from_data
    from .storyboard import workbench
    from .ai_storyboard.routing import vision_client
    from .fablecut_capture import capture_episode
    req=request_from_data(journal.data['request']);out=journal.path.parent;n=plan['number'];row=plan['row'];options=plan['options'];source=Path(plan['source'])
    if not source.is_file() or _digest(source,stop)!=plan['sourceSHA']:raise ValueError('此集来源已变化，无法沿用旧参数快照，请重新选择该集')
    settings=VideoSettings(**options['settings']);mode=options['mode'];failures=[];stages=plan['stages']
    def run(name,action):
        if stop():raise ProcessingCancelled()
        old=stages.get(name,{})
        artifacts=old.get('artifacts',[])
        if old.get('status')=='complete' and artifacts:
            try:
                if all(Path(a['path']).is_file() and Path(a['path']).stat().st_size==a['size'] and _digest(a['path'],stop)==a['sha256'] for a in artifacts):
                    log('delivery',f'第{n}集：复用已完成的{name}');return Journal._unpack_result(old.get('result'))
            except OSError:pass
        progress(f'第{n}集独立重跑 · {name}',None)
        stages[name]=dict(status='running');_save_plan(journal,plan,'独立重跑尚未完成')
        try:
            value=action()
            if stop():raise ProcessingCancelled()
            paths=Journal._result_paths(value)
            stages[name]=dict(status='complete',result=Journal._pack_result(value),artifacts=Journal._artifacts(paths))
            _save_plan(journal,plan,'独立重跑尚未完成')
            return value
        except ProcessingCancelled:
            stages[name]=dict(status='failed',error='用户停止，等待继续');_save_plan(journal,plan,'用户停止，等待继续');raise
        except Exception as error:
            text=f'{type(error).__name__}：{error}';failures.append(f'{name}：{text}');stages[name]=dict(status='failed',error=text);_save_plan(journal,plan,'；'.join(failures));log('delivery',f'第{n}集{name}失败 — {text}；其他独立步骤继续');return None
    target=Path(row['target']) if row.get('target') else None
    video_changed=False
    if options.get('video'):
        video=run('视频输出',lambda:works.process_video(source,target.parent,mode,settings,stop,filename=target.name,
                        on_progress=lambda p:progress(f'第{n}集独立重跑 · 视频输出',p),on_log=lambda m:log('main',m)))
        if video:
            target=works.rename_episode(Path(video),req.title,n,journal);video_changed=True
            journal.data.setdefault('episode_overrides',{})[str(n)]=dict(mode=mode,settings=_json_value(settings));journal.save()
            if not row['segmented']:journal.record(f'video:{n}','video',f'第{n}集视频输出',number=n,video=source,target=target,outputs=[target],mode=mode,settings=_json_value(settings))
            else:
                marker=source.with_suffix('.json')
                data=json.loads(marker.read_text(encoding='utf-8'));data['targetSHA']=_digest(target,stop);data['target']=str(target.resolve());marker.write_text(json.dumps(data),encoding='utf-8')
                segments=journal.data['steps'].get('video:full-series-segments',{})
                paths=[Path(p) for p in segments.get('pieces',[])] or [Path(segments['video'])]
                details={k:v for k,v in segments.items() if k not in ('kind','label','status','error','artifacts')}
                journal.record('video:full-series-segments','video',segments.get('label','整剧固定时长分段'),outputs=paths,**details)
    delivery_source=(target if target and target.is_file() and (row['segmented'] or video_changed or str(n) in journal.data.get('episode_overrides',{})) else source)
    delivery_sha=_digest(delivery_source,stop)
    if plan.get('deliverySourceSHA') not in (None,delivery_sha):
        # A formerly failed video may succeed during repair. Its old delivery
        # stages were produced from the prior file and must not pass as current.
        for stage in list(stages):
            if stage!='视频输出':stages.pop(stage,None)
    plan['deliverySourceSHA']=delivery_sha
    _save_plan(journal,plan,'独立重跑尚未完成')
    if options.get('delivery'):
        if req.deliver_clips or (req.deliver_editor_capture and n<=works.MAX_DELIVERY_ART_EPISODES):
            media=target if target and target.is_file() else delivery_source
            pieces=run('固定时长素材',lambda:works.slice_video(media,out/'素材' if req.deliver_clips else out/'.delivery-cache/editor-pieces',works.DEFAULT_SLICE_SECONDS,
                       prefix=media.stem,category='素材',should_stop=stop,encoder_mode=settings.encoder_mode,on_log=lambda m:log('delivery',m)))
            if pieces:
                journal.record(f'slices:{n}','slices',f'第{n}集固定时长素材',number=n,video=media,pieces=pieces,outputs=pieces,result=Journal._pack_result(pieces))
                if req.deliver_editor_capture and n<=works.MAX_DELIVERY_ART_EPISODES:
                    capture=out/'工程图输出'/f'{media.stem}.png'
                    def editor():
                        if not capture_episode(pieces,capture,f'{req.title} · 第{n}集',stop):raise IncompleteDelivery('剪辑器未产生截图')
                        return capture
                    result=run('剪辑器截图',editor)
                    if result:journal.record(f'editor:{n}','editor',f'第{n}集剪辑器截图',number=n,video=media,pieces=pieces,outputs=[result])
        need_engineering=(req.deliver_engineering or req.deliver_assets or req.deliver_proof) and n<=works.MAX_DELIVERY_ART_EPISODES
        if req.deliver_report or need_engineering or req.mode not in works.VIDEO_MODES or options.get('fresh_analysis'):
            cached=out/'.delivery-cache'/f'analysis-{n:04d}.json'
            def analyze():
                if cached.is_file() and not options.get('fresh_analysis') and not video_changed:
                    try:
                        old=load_analysis(cached)
                        if Path(old.video_path).resolve()==delivery_source.resolve() and all(not s.frame_path or Path(s.frame_path).is_file() for s in old.scenes):return cached
                    except (OSError,ValueError,KeyError,TypeError):pass
                frames=out/'.delivery-cache'/f'rerun-frames-{n:04d}'
                analysis=works.analyze_video(delivery_source,frames,whisper_model_size=req.whisper_model,include_transcript=req.mode==works.MODE_WITH_TRANSCRIPT,on_progress=lambda m:log('delivery',m))
                save_analysis(analysis,cached);return cached
            cache=run('内容分析',analyze)
            if cache:
                analysis=load_analysis(cache);journal.record(f'analysis:{n}','analysis',f'第{n}集内容分析',number=n,video=delivery_source,outputs=[cache])
                if req.deliver_report:
                    title=f'{works._safe_name(req.title)}-第{n}集' if req.mode in works.VIDEO_MODES else delivery_source.stem
                    report=run('分镜报告',lambda:works.export_analysis_docx(analysis,out/f'{title}_分镜分析.docx',title=f'{title} 分镜分析'))
                    if report:journal.record(f'report:{n}','report',f'第{n}集分镜报告',number=n,video=delivery_source,outputs=[report])
                if need_engineering:
                    root=out/'AI分镜工程图'
                    def engineering():
                        saved=root/f'episode-{n:04d}.json'
                        try:previous=json.loads(saved.read_text(encoding='utf-8')) if saved.is_file() else None
                        except (OSError,ValueError):previous=None
                        if options.get('fresh_vision'):previous={}
                        needs_ai=not previous or previous.get('sourceFingerprint')!=_digest(delivery_source,stop) or any(s.get('analysisStatus')!='complete' for s in previous.get('shots',[]))
                        client=vision_client() if needs_ai else None
                        episode=workbench.export_episode(root,n,delivery_source,analysis,client,log,stop,title=req.title,previous=previous,render=req.deliver_engineering)
                        if episode is None:raise IncompleteDelivery('工程图尚未生成')
                        record_episode(journal,n,delivery_source,episode)
                        step=journal.data['steps'][f'engineering:{n}']
                        if step['status']=='failed':raise IncompleteDelivery(step['error'])
                        return saved
                    run('AI工程图',engineering)
                    def index():
                        all_episodes=[json.loads(p.read_text(encoding='utf-8')) for p in sorted(root.glob('episode-*.json'))]
                        return workbench.export_index(root,req.title,[e for e in all_episodes if e.get('episode',0)<=works.MAX_DELIVERY_ART_EPISODES])
                    run('工程图索引',index)
        if n>works.MAX_DELIVERY_ART_EPISODES and (req.deliver_engineering or req.deliver_editor_capture):log('delivery',f'第{n}集超过前8集工程图上限，仅处理其他已选交付')
    rail_manifest=out/'分轨长图'/'分轨清单.json'
    if options.get('delivery') and rail_manifest.is_file():
        def rails():
            data=json.loads(rail_manifest.read_text(encoding='utf-8'))
            if str(n) not in data.get('episodes',{}):return None
            from .rail_delivery import export_rails
            result=export_rails(out,selected=[n],should_stop=stop,log=log,progress=progress)
            if result.get('failed'):raise IncompleteDelivery('此集分轨长图更新失败，请查看分轨清单内的原因')
            return Path(result['manifest'])
        run('已有分轨长图',rails)
    if video_changed or options.get('fresh_analysis') or options.get('fresh_vision'):
        for key,kind,label in [('demo-video','demo-video','工程演示视频'),('asset-catalog','asset-catalog','跨集资产识别')]:
            if key in journal.data['steps']:journal.record(key,kind,label,error=f'第{n}集独立重跑后内容可能变化，请检查并修复此汇总交付')
    if req.deliver_proof and not stop():works._export_proof(req,out,journal,log,stop,progress)
    if failures:
        _save_plan(journal,plan,'；'.join(failures));raise IncompleteDelivery('；'.join(failures))
    if target and target.is_file() and not stop():
        try:
            works.audit_outputs(out,req.title,works.journal_final_rows(journal),log,stop)
        except Exception as error:log('delivery',f'成片提审检查未完成 — {type(error).__name__}：{error}')
    _save_plan(journal,plan);log('delivery',f'第{n}集独立重跑已完成；其他集和全剧海报、脚本保持原记录')
    return 1,0


def segment_overrides_needing_restore(journal,segment_step,stop=lambda:False):
    """Identify customized final files that slicing will have to regenerate."""
    paths=segment_step.get('pieces') or ([segment_step['video']] if segment_step.get('video') else [])
    expected={str(Path(a['path']).resolve()):a['sha256'] for a in segment_step.get('artifacts',[])}
    numbers=[]
    for raw in journal.data.get('episode_overrides',{}):
        try:n=int(raw)
        except (ValueError,TypeError):continue
        if not 1<=n<=len(paths):continue
        path=Path(paths[n-1]);digest=expected.get(str(path.resolve()))
        if not path.is_file() or not digest or _digest(path,stop)!=digest:numbers.append(n)
    return sorted(numbers)


def restore_segment_overrides(journal,pieces,numbers,log,stop=lambda:False,progress=lambda *_:None):
    """Reapply local quality once to newly cut clean segments; never recurse slicing."""
    from . import works
    failed=0
    for n in numbers:
        if stop():raise ProcessingCancelled()
        if not 1<=n<=len(pieces):continue
        override=journal.data.get('episode_overrides',{}).get(str(n))
        if not override:continue
        row=dict(number=n,source=str(Path(pieces[n-1]).resolve()),target=str(Path(pieces[n-1]).resolve()),segmented=True)
        settings=VideoSettings(**override['settings']);settings.validate()
        if override['mode']!=works.MODE_NORMAL or settings.speed!=1 or settings.trim_head or settings.trim_tail or settings.merge_full_series or settings.dedup_strategy!='fixed':
            raise ValueError(f'第{n}集保存的逐集覆盖含有不允许的整剧时间/去重设置')
        plan=dict(number=n,row=row,source=row['source'],sourceSHA='',prepareBase=True,options=dict(video=True,delivery=False,mode=works.MODE_NORMAL,settings=_json_value(settings)),stages={})
        _save_plan(journal,plan,'重切后需要恢复此集画质参数')
        try:
            source=_base_segment(row,journal.path.parent,stop)
            plan.update(source=str(source.resolve()),sourceSHA=_digest(source,stop),prepareBase=False)
            _save_plan(journal,plan,'重切后需要恢复此集画质参数')
            progress(f'恢复第{n}集独立画质参数',None)
            target=Path(row['target'])
            result=works.process_video(source,target.parent,works.MODE_NORMAL,settings,stop,filename=target.name,
                on_progress=lambda p:progress(f'恢复第{n}集独立画质参数',p),on_log=lambda m:log('main',m))
            plan['stages']['视频输出']=dict(status='complete',result=Journal._pack_result(result),artifacts=Journal._artifacts([result]))
            marker=source.with_suffix('.json');data=json.loads(marker.read_text(encoding='utf-8'));data['targetSHA']=_digest(result,stop);marker.write_text(json.dumps(data),encoding='utf-8')
            _save_plan(journal,plan);log('delivery',f'第{n}集独立画质参数已恢复；未重复变速/去重')
        except ProcessingCancelled:
            _save_plan(journal,plan,'恢复逐集画质参数时停止，等待修复');raise
        except Exception as error:
            failed+=1;_save_plan(journal,plan,f'{type(error).__name__}：{error}')
            log('delivery',f'第{n}集独立画质恢复失败 — {type(error).__name__}：{error}；已保留干净分段，其他集继续')
    return failed

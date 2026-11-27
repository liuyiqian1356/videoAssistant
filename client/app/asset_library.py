"""Source-grounded, cross-episode assets with reference-conditioned design images."""
from pathlib import Path
import hashlib
import io
import threading
import functools
import json
import tempfile
from PIL import Image, ImageOps

from .project_store import LOCK, write_json, load_project, media_path
from .ai_storyboard.generator import _extract_json
from .ai_storyboard.retry import run_model_task, single_attempt

KINDS = {'character':'角色','scene':'场景','object':'道具'}


_TASK_LOCK = threading.Lock()

def exclusive(action):
    @functools.wraps(action)
    def wrapped(*args,**kwargs):
        if not _TASK_LOCK.acquire(blocking=False):
            raise RuntimeError('已有资产识别或生成任务正在运行，请等待完成')
        try:
            return action(*args,**kwargs)
        finally:
            _TASK_LOCK.release()
    return wrapped


def read_catalog(out):
    path=Path(out)/'AI资产库/assets.json'
    with LOCK:
        return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else dict(assets=[])


def save_catalog(out, data):
    with LOCK:
        write_json(Path(out)/'AI资产库/assets.json',data)


@exclusive
def import_asset(out, source, kind, name, description=''):
    """Copy a decoded image into the project; importing never invokes a model."""
    out, source = Path(out).resolve(), Path(source)
    name = name.strip()
    if kind not in KINDS or not 1 <= len(name) <= 80 or len(description) > 2000:
        raise ValueError('请选择类别，名称为1～80字，描述不超过2000字')
    if not source.is_file() or source.stat().st_size > 25*1024*1024:
        raise ValueError('参考图必须是本地文件且不超过25MB')
    with Image.open(source) as image:
        if image.format not in {'JPEG', 'PNG', 'WEBP'} or image.width*image.height > 40_000_000:
            raise ValueError('仅支持不超过4000万像素的JPG、PNG、WEBP参考图')
        image = ImageOps.exif_transpose(image).convert('RGBA')
        image.thumbnail((2048, 2048))
        clean = Image.new('RGB', image.size, 'white')
        clean.paste(image, mask=image.getchannel('A'))
        payload = io.BytesIO(); clean.save(payload, format='PNG')
    digest = hashlib.sha256(payload.getvalue()).hexdigest()
    aid = 'upload-' + hashlib.sha256((kind+':'+name+':'+digest).encode()).hexdigest()[:16]
    folder = out/'AI资产库'; folder.mkdir(parents=True, exist_ok=True)
    destination = folder/f'imported-{digest[:24]}.png'
    with tempfile.NamedTemporaryFile(dir=folder, suffix='.png', delete=False) as temp:
        temporary = Path(temp.name); temp.write(payload.getvalue())
    try: temporary.replace(destination)
    finally: temporary.unlink(missing_ok=True)
    data = read_catalog(out)
    reference = dict(id=aid, origin='uploaded', imagePath=destination.relative_to(out).as_posix(), description=description)
    asset = dict(id=aid, kind=kind, name=name, description=description, origin='uploaded',
                 referenceIds=[aid], imagePath=reference['imagePath'], status='uploaded')
    # Re-importing the same reference does not discard a verified generated image.
    if not any(a['id'] == aid for a in data['assets']): data['assets'].append(asset)
    data.setdefault('references', [])
    if not any(r['id'] == aid for r in data['references']): data['references'].append(reference)
    save_catalog(out, data)
    return next(a for a in data['assets'] if a['id'] == aid)


def _evidence(out):
    root, episodes=load_project(out)
    all_shots=[(e,s) for e in episodes for s in e['shots']]
    if not all_shots:
        raise ValueError('请先生成分镜工程图或工程演示视频，再识别资产')
    # Spread bounded image input across the entire available project.
    positions=sorted({round(i*(len(all_shots)-1)/max(1,min(8,len(all_shots))-1)) for i in range(min(8,len(all_shots)))})
    references=[]
    for position in positions:
        episode,shot=all_shots[position]
        path=media_path(root,shot['previewPath'])
        references.append(dict(id=f'e{episode["episode"]}-s{shot["index"]}',episode=episode['episode'],
            shot=shot['index'],imagePath=path.relative_to(Path(out).resolve()).as_posix(),
            description=shot['analysis'].get('shot_summary','')[:180],fingerprint=episode['sourceFingerprint']))
    digest=hashlib.sha256(json.dumps(references,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    return references,digest


@exclusive
def identify_assets(out, log=lambda *_:None, should_stop=lambda:False, force=False):
    from .ai_storyboard.routing import vision_client,route_label
    references,digest=_evidence(out)
    old=read_catalog(out)
    if not force and old.get('sourceHash')==digest:
        return old
    client=single_attempt(vision_client())
    paths=[media_path(out,r['imagePath']) for r in references]
    prompt=('按输入图片和对应说明建立跨集共用的角色、场景、道具资产目录。同一人或同一物件合并；'
            '只记录可见且可辨认的主体，不猜角色真名或画外信息。角色用可识别外观命名。'
            '返回JSON对象 assets 数组，每项 kind(character/scene/object)、name、description(外观细节)、'
            'referenceIds(必须来自下列实际图片ID，至少一个)。最多30项。'
            '图片按如下顺序：'+json.dumps(references,ensure_ascii=False))
    def action():
        data=_extract_json(client.describe('你是影视资产整理师。只输出合法JSON，不编造不可见信息。',prompt,paths))
        rows=data.get('assets')
        if not isinstance(rows,list) or not rows or len(rows)>30:
            raise ValueError('视觉模型没有返回1～30项可用资产')
        valid={r['id'] for r in references};assets=[];seen={}
        for row in rows:
            if not isinstance(row,dict):raise ValueError('资产条目格式错误')
            kind=row.get('kind');name=row.get('name');description=row.get('description');refs=row.get('referenceIds')
            if (kind not in KINDS or not isinstance(name,str) or not 1<=len(name.strip())<=80
                or not isinstance(description,str) or not 1<=len(description.strip())<=2000
                or not isinstance(refs,list) or not refs or any(not isinstance(r,str) or r not in valid for r in refs)):
                raise ValueError('资产名称、描述或参考图ID无效')
            key=(kind,name.strip().casefold())
            if key in seen:
                existing=assets[seen[key]]
                existing['referenceIds']=list(dict.fromkeys(existing['referenceIds']+refs))
                continue
            seen[key]=len(assets)
            aid=hashlib.sha256((kind+':'+name.strip()).encode()).hexdigest()[:16]
            assets.append(dict(id=aid,kind=kind,name=name.strip(),description=description.strip(),
                               referenceIds=list(dict.fromkeys(refs)),status='pending'))
        return assets
    assets,_=run_model_task(action,label='跨集资产识别',log=log,should_stop=should_stop,model_client=client)
    for row in assets:
        previous=next((a for a in old.get('assets',[]) if a['id']==row['id']),{})
        if (old.get('sourceHash')==digest and row['description']==previous.get('description')):
            for key in ('status','imagePath','generationPrompt','generationRoute','error'):
                if key in previous:row[key]=previous[key]
    assets.extend(a for a in old.get('assets', []) if a.get('origin') == 'uploaded')
    references.extend(r for r in old.get('references', []) if r.get('origin') == 'uploaded')
    data=dict(schemaVersion=1,sourceHash=digest,references=references,assets=assets,analysisRoute=getattr(client,'route_info',{}))
    save_catalog(out,data)
    log('delivery',f'资产目录已生成：{len(assets)} 项（角色／场景／道具）')
    return data


@exclusive
def generate_asset(out, aid, log=lambda *_:None, should_stop=lambda:False, force=False):
    out=Path(out)
    from .ai_storyboard.routing import image_client,vision_client,route_label
    data=read_catalog(out)
    asset=next((a for a in data['assets'] if a['id']==aid),None)
    if asset is None:raise ValueError('资产不存在，请重新识别')
    if not force and asset.get('status')=='complete' and asset.get('imagePath'):
        try:
            cached=media_path(out,asset['imagePath'])
            with Image.open(cached) as picture:
                picture.verify()
            return asset
        except Exception:
            asset['status']='pending'
    try:
        image=single_attempt(image_client());vision=single_attempt(vision_client())
        if not getattr(image,'supports_reference_image',False):
            raise ValueError('资产设定图需要支持参考图的图片模型，请在AI配置中切换图片模型')
        refs=[r for r in data['references'] if r['id'] in asset['referenceIds']]
        if not refs: raise ValueError('资产缺少参考图，请重新识别资产或导入参考图')
        # The first image need not contain the asset. Select evidence before
        # spending an image request, and use that same evidence for verification.
        if asset.get('origin')!='uploaded':
            refs=data['references'][:8]
            def choose_reference():
                result=_extract_json(vision.describe('你是资产证据核对员，只输出JSON。',
                    f'从图片中寻找实际可见的{KINDS[asset["kind"]]}：{asset["name"]}，{asset["description"]}。'
                    '不要推测画外物件。返回 referenceId（最清晰且确实包含该资产的图片ID）；都没有则返回null。图片顺序ID：'
                    +json.dumps([r['id'] for r in refs],ensure_ascii=False),
                    [media_path(out,r['imagePath']) for r in refs]))
                selected=next((r for r in refs if r['id']==result.get('referenceId')),None)
                if selected is None: raise ValueError('资产在所引用的关键帧中不可见，请重新识别或手动导入正确参考图')
                return selected
            ref,_=run_model_task(choose_reference,label=f'资产「{asset["name"]}」参考图筛选',log=log,should_stop=should_stop,model_client=vision)
        else: ref=refs[0]
        reference=media_path(out,ref['imagePath'])
        source_label='用户上传的参考图' if ref.get('origin')=='uploaded' else '原片参考图'
        layout={'character':'同一人物的清晰全身或半身角色设定图，保持脸型、发型、衣着和年龄，不添加陌生人物',
                'scene':'原场景的干净环境设定图，保持空间结构、时代和重要装饰',
                'object':'只呈现这一件原道具，保留外形、材质、颜色和细节；用简单中性背景，不添加人物、桌椅、其他道具或新组合场景' }[asset['kind']]
        prompt=f'依据参考图片制作{KINDS[asset["kind"]]}设定图：{asset["name"]}。{asset["description"]}。{layout}。不添加文字、标注、标题，不仿造品牌或屏幕内容中的文字，屏幕采用无字画面。保持参考图身份和风格。'
        folder=Path(out)/'AI资产库';folder.mkdir(exist_ok=True)
        target=folder/f'{asset["kind"]}-{aid}.png'
        with tempfile.TemporaryDirectory(dir=folder) as temporary:
            candidate=Path(temporary)/'candidate.png'
            def action():
                payload=image.generate(prompt,reference_image=reference)
                with Image.open(io.BytesIO(payload)) as picture:
                    picture.convert('RGB').save(candidate)
                def verify():
                    return _extract_json(vision.describe('你是设定图核对员，只输出JSON。',
                    f'图片1是{source_label}，图片2是生成的独立{KINDS[asset["kind"]]}设定图。核对{asset["name"]}：{asset["description"]}。'
                    '仅当人物身份/物件外形/场景结构符合参考图且没有明显畸变时返回 verified:true；否则false。'
                    '返回JSON verified(bool)和reason(string)。',[reference,candidate]))
                verdict,_=run_model_task(verify,label=f'资产「{asset["name"]}」核对',log=log,should_stop=should_stop,model_client=vision)
                if verdict.get('verified') is not True:
                    raise ValueError('资产图核对未通过：'+str(verdict.get('reason','未确认一致性'))[:500])
                return verdict
            verdict,_=run_model_task(action,label=f'资产设定图「{asset["name"]}」生成与核对',log=log,
                                     should_stop=should_stop,model_client=image)
            candidate.replace(target)
        asset.update(status='complete',imagePath=target.relative_to(out).as_posix(),generationPrompt=prompt,
                     generationRoute=getattr(image,'route_info',{}),verificationRoute=getattr(vision,'route_info',{}),verification=verdict)
        asset.pop('error',None)
        log('delivery',f'资产设定图已交付：{asset["name"]}；核对模型：{route_label(vision)}')
    except Exception as error:
        asset.update(status='failed',error=str(error))
        raise
    finally:
        save_catalog(out,data)
    return asset


def export_assets(out, log, should_stop, journal):
    data=journal.call('asset-catalog','asset-catalog','跨集资产识别',lambda:identify_assets(out,log,should_stop))
    for asset in data['assets']:
        if should_stop():return
        try:
            journal.call('asset:'+asset['id'],'asset-image',f'资产图：{asset["name"]}',
                lambda aid=asset['id']:generate_asset(out,aid,log,should_stop),asset_id=asset['id'])
        except Exception as error:
            log('delivery',f'资产设定图生成失败：{asset["name"]} — {error}')

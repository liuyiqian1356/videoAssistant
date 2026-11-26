"""Persist project edits independently from automatic analysis caches."""
from pathlib import Path
import datetime
import json
import threading

LOCK = threading.RLock()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix+'.writing')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    temporary.replace(path)


def load_project(out):
    out = Path(out)
    root = out/'AI分镜工程图'
    paths = sorted(root.glob('episode-*.json'))
    if not paths:
        root = out/'.delivery-cache/demo-project'
        paths = sorted(root.glob('episode-*.json'))
    manifest = root/'storyboard-workbench.json'
    if manifest.is_file():
        current = json.loads(manifest.read_text(encoding='utf-8')).get('episodes', [])
        if current:
            numbers = {int(e['episode']) for e in current}
            paths = [p for p in paths if int(p.stem.split('-')[-1]) in numbers]
    episodes = [json.loads(path.read_text(encoding='utf-8')) for path in paths]
    for episode in episodes:
        episode['projectRootRelative'] = '../..' if root.name == 'demo-project' else '..'
        apply_edits(episode,out)
    return root, episodes


def shot_key(episode, shot):
    return f"{episode['sourceFingerprint']}:{shot['startMs']}:{shot['endMs']}"


def apply_edits(episode, out):
    with LOCK:
        path = Path(out)/'.workbench-edits.json'
        edits = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        catalog_path = Path(out)/'AI资产库/assets.json'
        catalog = json.loads(catalog_path.read_text(encoding='utf-8')) if catalog_path.is_file() else {}
        assets = {a['id']: a for a in catalog.get('assets', [])}
        refs = {r['id']: r for r in catalog.get('references', [])}
        for shot in episode['shots']:
            edit = edits.get(shot_key(episode, shot), {})
            if 'prompt' in edit:
                shot['analysis']['prompt'] = edit['prompt']
                shot['promptEdited'] = True
                shot['promptUpdatedAt'] = edit['updatedAt']
            # An explicit empty list means the user deliberately removed all bindings.
            ids = edit.get('assetIds')
            if ids is None:
                ids = [a['id'] for a in assets.values() if any(
                    refs.get(r, {}).get('episode') == episode['episode']
                    and refs.get(r, {}).get('shot') == shot['index']
                    and refs.get(r, {}).get('fingerprint') == episode['sourceFingerprint']
                    for r in a.get('referenceIds', []))]
            shot['assetIds'] = ids
            shot['bindingsManual'] = 'assetIds' in edit
            shot['assetReferences'] = []
            for aid in ids:
                asset = assets.get(aid)
                if asset is None:
                    shot['assetReferences'].append(dict(id=aid, name='资产已缺失', status='missing'))
                    continue
                item = {k: asset.get(k, '') for k in ('id', 'name', 'kind', 'status', 'origin', 'imagePath')}
                if not item['imagePath']:
                    item['imagePath'] = next((refs[r]['imagePath'] for r in asset.get('referenceIds', []) if r in refs), '')
                shot['assetReferences'].append(item)


def _save_edit(out, episode_number, shot_index, changes):
    with LOCK:
        root, episodes = load_project(out)
        episode = next(e for e in episodes if e['episode'] == episode_number)
        shot = next(s for s in episode['shots'] if s['index'] == shot_index)
        path = Path(out)/'.workbench-edits.json'
        edits = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        edits.setdefault(shot_key(episode, shot), {}).update(changes)
        write_json(path, edits)
        apply_edits(episode, out)
        write_json(root/f'episode-{episode_number:04d}.json', episode)
        from .storyboard.workbench import _episode_html, export_index
        page = root/'render'/f'episode-{episode_number:04d}'/'page.html'
        if page.is_file():
            page.write_text(_episode_html(episode), encoding='utf-8')
        export_index(root, episode.get('workTitle') or Path(out).name, episodes)
    return episode


def save_prompt(out, episode_number, shot_index, text):
    if len(text) > 12000:
        raise ValueError('提示词请控制在12000字以内')
    return _save_edit(out, episode_number, shot_index,
                      dict(prompt=text, updatedAt=datetime.datetime.now().isoformat(timespec='seconds')))


def save_asset_bindings(out, episode_number, shot_index, asset_ids):
    from .asset_library import read_catalog
    with LOCK:
        valid = {a['id'] for a in read_catalog(out)['assets']}
        if not isinstance(asset_ids, list) or len(asset_ids) > 16 or any(
                not isinstance(aid, str) or aid not in valid for aid in asset_ids):
            raise ValueError('每个镜头最多绑定16项现有资产，请重新选择')
        return _save_edit(out, episode_number, shot_index,
                          dict(assetIds=list(dict.fromkeys(asset_ids))))


def media_path(root, relative):
    root=Path(root).resolve()
    path=(root/relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('项目媒体缺失或路径超出项目目录')
    return path

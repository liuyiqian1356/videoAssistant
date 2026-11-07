"""Offline editor-style navigation and working tools for storyboard delivery."""
import html
from urllib.parse import quote

TOOLBAR_CSS = """
.editor-nav,.project-bar,.editor-tools{display:flex;align-items:center;justify-content:space-between;
 padding:10px 22px;border-bottom:1px solid #263247;background:#0b111c;gap:16px}
.editor-nav{min-height:58px}.editor-nav nav,.tool-group{display:flex;align-items:center;gap:12px;min-width:0}
.editor-logo{font-size:18px;font-weight:750;color:#edf5ff;white-space:nowrap;margin-right:18px}
.editor-logo i{font-style:normal;background:#367ff5;border-radius:7px;padding:4px 8px;margin-right:9px}
button,.tool-link{border:1px solid #29394f;border-radius:6px;background:#141f2f;color:#c8d8ee;
 padding:7px 13px;font:inherit;cursor:pointer;text-decoration:none;white-space:nowrap}
button:hover,.tool-link:hover{background:#243c58}button:focus-visible,a:focus-visible{outline:2px solid #6ab5ff;outline-offset:3px}
.editor-nav button{border:0;background:transparent;border-radius:0;padding:10px 4px;border-bottom:2px solid transparent}
.editor-nav button[aria-selected=true]{color:#fff;border-bottom-color:#519cff}
.project-bar{min-height:64px}.project-name{font-size:16px;color:#edf4ff;font-weight:650;overflow-wrap:anywhere}
.primary-tool{background:#337ef2;color:white;border-color:#5c9bff}.editor-state{font-size:12px;color:#8fa6c4;white-space:nowrap}
.editor-state:before{content:'●';color:#30cd9c;margin-right:7px}.editor-tools{padding-top:12px;padding-bottom:12px}
.editor-tools input{width:340px;max-width:100%;background:#101b2a;border:1px solid #2b405d;border-radius:6px;
 color:#e2edff;font:inherit;padding:9px 12px}.editor-tools input::placeholder{color:#7a91ad}
.episode-summary{max-width:1400px;margin:16px auto 0;padding:12px 17px;border:1px solid #254157;
 border-left:3px solid #27c4ae;border-radius:8px;display:flex;justify-content:space-between;gap:20px;background:#101a28}
.view-panel{max-width:1440px;margin:auto;padding:18px}.view-panel[hidden],article[hidden]{display:none!important}
.material-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}.material-grid figure{background:#111d2c;padding:10px;border-radius:8px}
.asset-card,.task-card{padding:18px;border:1px solid #293b55;background:#111c2b;border-radius:8px;margin-bottom:14px}
.asset-card p{white-space:pre-wrap}.toolbar-note{color:#7e95b1;font-size:12px}
header.workbench-heading{max-width:none;margin:0;padding:0;border:0}
@media print{.editor-tools,.toolbar-note{display:none}body{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


def toolbar_html(episode):
    title = html.escape(episode.get("workTitle") or episode["sourcePath"])
    number = episode["episode"]
    shots = episode["shots"]
    complete = sum(shot.get("analysisStatus") == "complete" for shot in shots)
    return f'''<header class="workbench-heading">
<div class="editor-nav"><nav aria-label="分镜工作台">
<span class="editor-logo"><i>▰</i>分镜工作台</span>
<button data-view="storyboard" role="tab" aria-selected="true">分镜脚本</button>
<button data-view="materials" role="tab" aria-selected="false">素材库</button>
<button data-view="characters" role="tab" aria-selected="false">角色资产</button>
<button data-view="tasks" role="tab" aria-selected="false">交付任务</button></nav>
<span class="editor-state">离线交付 · 关键帧已保存</span></div>
<div class="project-bar"><div class="tool-group"><a class="tool-link" href="../../index.html">‹ 全部分集</a>
<span class="project-name">{title} · 第{number}集</span></div>
<div class="tool-group"><button id="preview-tool">画面预览</button>
<button id="export-data">导出分镜数据</button><button class="primary-tool" id="print-tool">打印／保存 PDF</button></div></div>
<div class="editor-tools"><div class="tool-group"><label for="shot-search">筛选分镜</label>
<input id="shot-search" type="search" placeholder="搜索镜头、人物、场景或台词…"></div>
<div class="tool-group"><button id="reset-tool">显示全部镜头</button><span class="toolbar-note">源视频分析与交付视图</span></div></div>
<div class="episode-summary"><span>第{number}集 · <b>{len(shots)} 个镜头</b> · {episode['durationMs'] / 1000:.1f} 秒</span>
<span>视觉描述完成 {complete}/{len(shots)} · 预览及四宫格参考已提取</span></div></header>'''


def extra_panels(episode):
    materials, characters, tasks = [], [], []
    for shot in episode["shots"]:
        number = shot["index"]
        for path, label in zip([shot["previewPath"], *shot["referencePaths"]], ("预览", "起幅", "动作 A", "动作 B", "结束")):
            url = "../../" + quote(path)
            materials.append(f'<figure><a href="{url}" target="_blank"><img src="{url}" alt="镜头{number} {label}"></a>'
                             f'<figcaption>镜头 {number:02d} · {label}</figcaption></figure>')
        description = html.escape(shot["analysis"].get("character_asset") or "暂无角色描述，需完成视觉分析。")
        characters.append(f'<section class="asset-card"><h2>镜头 {number:02d} · 角色资产</h2><p>{description}</p></section>')
        status = {"complete": "已完成", "failed": "分析失败，可重新处理", "unavailable": "未配置可用视觉模型"}.get(shot.get("analysisStatus"), "未分析")
        tasks.append(f'<section class="task-card"><h2>镜头 {number:02d}</h2><p>关键帧：已提取 · 视觉描述：{status}</p></section>')
    return ('<div id="materials-view" class="view-panel" hidden><h1>素材库</h1><div class="material-grid">'
            + ''.join(materials) + '</div></div><div id="characters-view" class="view-panel" hidden><h1>角色资产</h1>'
            + ''.join(characters) + '</div><div id="tasks-view" class="view-panel" hidden><h1>交付任务</h1>'
            + ''.join(tasks) + '</div>')


TOOLBAR_SCRIPT = """
const tabs = Array.from(document.querySelectorAll('[data-view]'));
function showView(name){
  tabs.forEach(tab => tab.setAttribute('aria-selected', String(tab.dataset.view === name)));
  ['storyboard','materials','characters','tasks'].forEach(view => {
    document.getElementById(view+'-view').hidden = view !== name;
  });
}
tabs.forEach(tab => tab.addEventListener('click', () => showView(tab.dataset.view)));
const search = document.getElementById('shot-search');
search.addEventListener('input', () => {
  showView('storyboard');
  const keyword = search.value.trim().toLocaleLowerCase();
  document.querySelectorAll('article[data-shot]').forEach(card => {
    card.hidden = !card.textContent.toLocaleLowerCase().includes(keyword);
  });
});
document.getElementById('reset-tool').onclick = () => { search.value=''; search.dispatchEvent(new Event('input')); };
document.getElementById('preview-tool').onclick = () => {
  showView('storyboard');
  const first = document.querySelector('article:not([hidden]) .preview');
  if(first) first.scrollIntoView({behavior:'smooth', block:'center'});
};
document.getElementById('export-data').onclick = () => {
  const blob = new Blob([document.getElementById('episode-data').textContent], {type:'application/json'});
  const url = URL.createObjectURL(blob), link = document.createElement('a');
  link.href=url; link.download='episode-storyboard.json'; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
document.getElementById('print-tool').onclick = () => window.print();
"""

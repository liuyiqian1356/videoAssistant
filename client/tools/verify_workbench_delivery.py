"""Real Chromium integration checks. Media and analysis are explicitly test fixtures."""
import sys,json,copy,hashlib,subprocess
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.demo_video import publish_workbench,build_tour,current_workbench_files
from app.browser_capture import serve_directory,capture_png,record_page
from app.media_tools import executable
from app.dedup.processor import probe
from PIL import Image,ImageDraw
import argparse
parser=argparse.ArgumentParser(description='Validate interactive delivery using test fixtures, without calling AI')
parser.add_argument('--output',type=Path,required=True)
parser.add_argument('--record',action='store_true',help='Also render the complete MP4 tour with audio')
args=parser.parse_args()
root=args.output.resolve();root.mkdir(parents=True,exist_ok=True)
cache=root/'cache';cache.mkdir(exist_ok=True)
subprocess.run([executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc2=size=360x640:rate=24','-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','3','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',str(root/'样例视频.mp4')],check=True)
Image.new('RGB',(360,640),'#52729b').save(cache/'frame.jpg')
episodes=[]
for i in range(1,5):
 episodes.append(dict(episode=i,sourcePath='样例视频.mp4',durationMs=3000,shots=[dict(index=j,startMs=(j-1)*1500,endMs=j*1500,previewPath='frame.jpg',clipPath='clip.mp4',analysisStatus='complete',analysis=dict(segment_title=f'测试镜头 {j}',shot_summary='测试资料：竖屏画面，用于验证交付工作台。',prompt='测试提示词：人物从左向右走动，镜头保持稳定。\n'*12,character_asset='测试角色',novel_text='测试剧情'),assetReferences=[dict(id='role',name='测试角色',kind='character',status='uploaded',imagePath='frame.jpg')]) for j in (1,2)]))
import shutil
shutil.copyfile(root/'样例视频.mp4',cache/'clip.mp4')
for name,color in [('start','navy'),('motion','green'),('end','purple')]:
 Image.new('RGB',(360,640),color).save(cache/f'{name}.jpg')
episodes[0]['shots'][0]['referencePaths']=['start.jpg','missing.jpg','motion.jpg','end.jpg']
episodes[0]['shots'][0]['screenText']=['画面字幕 <示例>','门牌 203']
episodes[0]['shots'][0]['composition']={'foreground':'old-person.png','background':'old-scene.jpg'}
steps,duration=build_tour(episodes)
data=dict(title='工作台交付验证 · 测试样例',episodes=episodes,steps=steps,duration=duration,assets=[dict(id='role',name='测试角色',kind='character',status='uploaded',imagePath='frame.jpg',description='测试上传参考')],scriptFiles=[dict(name='测试剧本.md',text='测试剧本正文')],clipOrigin='原片／处理成片；分析为测试数据')
page=publish_workbench(root,cache,data,[root/'样例视频.mp4']*4,lambda:False,lambda *a:print(*a,flush=True))
from urllib.parse import quote,unquote
manifest=json.loads((root/'工作台素材/project.json').read_text(encoding='utf-8'))
reference_paths=manifest['episodes'][0]['shots'][0]['referencePaths']
assert 'composition' not in manifest['episodes'][0]['shots'][0]
assert reference_paths[1]=='' and len(reference_paths)==4
assert all(root/unquote(path) in current_workbench_files(root,False) for path in reference_paths if path)
prepare='''(async()=>{if(window.__tested)return true; if(!window.demoReady)return false; window.__tested=true;
 const assert=(v,s)=>{if(!v)throw Error(s)};
 render('assets');assert(main.textContent.includes('测试角色'),'已有资产未展示');
 const assets=project.assets;project.assets=[];render('assets');
 assert(main.textContent.includes('分镜参考帧'),'未展示真实分镜参考');
 assert(main.querySelectorAll('img').length===2,'当前集参考图片数量错误');
 await Promise.all(Array.from(main.querySelectorAll('img')).map(i=>i.decode()));
 assert(Array.from(main.querySelectorAll('img')).every(i=>i.naturalWidth>0),'参考素材无法加载');
 project.assets=assets;render('assets');
 const unboundShot=shot(),originalBindings=unboundShot.assetReferences;unboundShot.assetReferences=[];
 render('flow');assert(main.querySelector('.inputs > h2')?.textContent==='分镜制作流程'&&!main.querySelector('.flow-toolbar h2'),'流程图标题未移至参考图片上方');
 assert(!main.querySelector('.inputs').textContent.includes('分镜参考帧'),'流程图仍显示旧标题');
 assert(main.querySelectorAll('.flow-node').length===3&&main.querySelectorAll('.output').length===1,'短镜头应显示两张图与文字节点');
 assert(main.querySelector('#copy-screen-text').closest('.flow-node').textContent.includes('画面字幕 <示例>'),'画面文字节点缺失');
 const oldEnd=shot().endMs;shot().endMs=shot().startMs+3000;render('flow');
 assert(main.querySelectorAll('.flow-node').length===4,'较长镜头应显示三张图与文字节点');
 assert(main.querySelector('.inputs').textContent.includes('动作 B')&&!main.querySelector('.inputs').textContent.includes('动作 A'),'缺失参考帧导致标签错位');
 shot().endMs=oldEnd;render('flow');
 const ports=Array.from(main.querySelectorAll('.inputs .flow-port')).map(p=>p.getBoundingClientRect().left);
 assert(ports.every(x=>Math.abs(x-ports[0])<1),'素材端口未对齐到独立连线通道');
 await Promise.all(Array.from(main.querySelectorAll('.flow-node img')).map(i=>i.decode()));
 const wires=main.querySelector('.flow-wires'),pixels=wires.getContext('2d').getImageData(0,0,wires.width,wires.height).data;
 assert(pixels.some((value,index)=>index%4===3&&value>0),'素材节点没有绘制连线');
 assert(!main.textContent.includes('此镜头尚未绑定资产'),'参考帧被误报为缺少资产');
 assert(!main.querySelector('.inputs').textContent.includes('测试角色'),'把未绑定资产误连到镜头');
 unboundShot.assetReferences=originalBindings;
 assert(document.querySelectorAll('[data-shot]').length===2,'镜头导航未收起逐镜头按钮');
 document.querySelector('[data-shot="1"]').click();assert(tab==='flow'&&shotIndex===1,'流程图镜头切换跳转错误');
 assert(!main.querySelector('#copy-screen-text'),'无文字镜头显示了文字节点');
 assert(main.querySelector('.inputs').textContent.includes('镜头 2 参考画面'),'流程图没有跟随镜头切换');
 const flowShot=shot(),savedRefs=flowShot.assetReferences;
 flowShot.assetReferences=[assets[0]];render('flow');
 assert(main.querySelector('.inputs').textContent.includes('测试角色'),'实际绑定资产未显示');
 flowShot.assetReferences=[];flowShot.bindingsManual=true;render('flow');
 assert(!main.querySelector('.inputs').textContent.includes('测试角色'),'显式解绑后仍显示资产连线');
 flowShot.assetReferences=savedRefs;delete flowShot.bindingsManual;
 const sample=project.episodes[0].shots[1],savedClip=sample.clipPath,savedSteps=project.steps;
 delete sample.clipPath;project.steps=[{kind:'clip',start:0,seconds:1,episode:0,shot:1}];current=-1;
 await window.demoFrame(.2);assert(main.querySelector('video').currentTime>=1.6,'HTML导览未从源视频分镜起点播放');
 sample.clipPath=savedClip;project.steps=savedSteps;current=-1;
 document.querySelector('[data-episode="3"]').click();assert(document.querySelector('#subtitle').textContent.includes('第 4 集'),'第四集不可点击');
 for(const name of ['scripts','prompt','flow','video','info','assets']){document.querySelector('[data-tab="'+name+'"]').click();assert(main.innerHTML.length>40,'空模块'+name)}
 render('prompt');assert(!main.textContent.includes('AI分析已完成'),'分镜预览仍显示分析标签');
 render('info');const source=main.querySelector('details');assert(source&&!source.open,'来源说明应默认折叠');
 source.querySelector('summary').click();assert(source.open&&source.textContent.includes(project.clipOrigin),'来源说明无法查看');
 document.querySelector('[data-tab="prompt"]').click();
 const selector=main.querySelector('#shot-select');selector.value='1';selector.dispatchEvent(new Event('change',{bubbles:true}));
 assert(main.textContent.includes('测试镜头 2'),'分镜下拉切换失败');
 await openShot(1);assert(document.querySelector('.dialog video').currentTime>=1.4,'片段起点错误');document.querySelector('#close-shot').click();assert(!document.querySelector('.dialog'),'片段未关闭');
 const old=navigator.mediaDevices.getDisplayMedia;navigator.mediaDevices.getDisplayMedia=async()=>{throw new DOMException('cancel','NotAllowedError')};await document.querySelector('#record').onclick();assert(!document.querySelector('#record').disabled,'授权取消未恢复按钮');navigator.mediaDevices.getDisplayMedia=old;
 const canvas=document.createElement('canvas');canvas.width=320;canvas.height=180;const ctx=canvas.getContext('2d');const timer=setInterval(()=>{ctx.fillStyle='blue';ctx.fillRect(0,0,320,180)},40);
 const oldDuration=project.duration,oldSteps=project.steps;project.duration=.6;project.steps=[{kind:'assets',start:0,seconds:.6}];
 const oldCreate=URL.createObjectURL,oldClick=HTMLAnchorElement.prototype.click;
 URL.createObjectURL=blob=>{window.__recordedBytes=blob.size;return oldCreate(blob)};HTMLAnchorElement.prototype.click=function(){};
 navigator.mediaDevices.getDisplayMedia=async()=>canvas.captureStream(12);await document.querySelector('#record').onclick();
 for(let n=0;n<30&&!window.__recordedBytes;n++)await new Promise(r=>setTimeout(r,50));assert(window.__recordedBytes>0,'浏览器录屏未输出数据');
 clearInterval(timer);navigator.mediaDevices.getDisplayMedia=old;URL.createObjectURL=oldCreate;HTMLAnchorElement.prototype.click=oldClick;project.duration=oldDuration;project.steps=oldSteps;
 render('flow');return true;})()'''
# capture preparation doesn't await promises; replace with explicit completed signal.
prepare="(()=>{if(!window.__testStarted){window.__testStarted=true;("+prepare+").then(()=>window.__testDone=true).catch(e=>window.__testError=e.message)}if(window.__testError)throw Error(window.__testError);return window.__testDone===true})()"
with serve_directory(root) as base:
 capture_png(base+'/'+quote(page.name),root/'工作台流程图.png',lambda:False,prepare=prepare,ready='window.__testDone === true')
 # Walk through the full tour in the actual private Chromium runtime.
 public=json.loads((root/'工作台素材/project.json').read_text(encoding='utf-8'))
 audios=[dict(path=root/unquote(public['episodes'][s['episode']]['shots'][s['shot']]['clipPath']),start=s['start'],seconds=s['seconds']) for s in steps if s['kind']=='clip']
 if args.record:record_page(base+'/'+quote(page.name),root/'工程演示视频.mp4',duration,lambda:False,lambda p:print('record',p,flush=True),audio_segments=audios)
capture_png(page.as_uri(),root/'离线工作台验证.png',lambda:False,prepare=prepare,ready='window.__testDone === true')
if args.record:
 info=probe(root/'工程演示视频.mp4');assert info['has_audio'];assert abs(info['duration']-duration)<.3
 import array,math
 def rms(at):
  raw=subprocess.run([executable('ffmpeg'),'-v','error','-ss',str(at),'-i',str(root/'工程演示视频.mp4'),'-t','0.2','-map','0:a','-ac','1','-ar','48000','-f','s16le','pipe:1'],capture_output=True,check=True).stdout
  values=array.array('h',raw);return math.sqrt(sum(v*v for v in values)/max(1,len(values)))
 assert rms(.2)<10,'非片段阶段意外有声音'
 assert rms(audios[0]['start']+.3)>100,'片段声音未按导览时间出现'
 print('SUCCESS',json.dumps(info),flush=True)
else:print('Interactive checks passed',flush=True)


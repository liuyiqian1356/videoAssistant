"""Frozen-runtime smoke test with synthetic content; no user data or AI calls."""
import json
import subprocess
import traceback
from pathlib import Path


def main(folder):
    root = Path(folder)
    root.mkdir(parents=True, exist_ok=True)
    report = {"success": False}
    try:
        from . import native_core
        report['nativeCore']=native_core.call('ping')
        if not report['nativeCore'] or report['nativeCore'].get('engine')!='rust':raise RuntimeError('Rust media core missing in frozen runtime')
        native_core.call('pairs',items=[{'duration':1,'hashes':['18446744073709551615']},{'duration':1,'hashes':['18446744073709551615']}],distance=0,ratio=0)
        import cv2
        import onnxruntime
        import numpy as np
        report['opencv'] = cv2.__version__
        report['onnxruntime'] = onnxruntime.__version__
        assert cv2.cvtColor(np.zeros((8,8,3),dtype=np.uint8),cv2.COLOR_BGR2GRAY).shape==(8,8)
        from .browser_capture import _browser, capture_png
        from .fablecut_capture import capture_episode
        from .media_tools import executable
        from .process_utils import hidden_process_options
        from .storyboard.workbench import export_episode
        from .storyboard.models import VideoAnalysis
        report["browser"] = _browser()
        page = root / "工程页面.html"
        page.write_text('<html><meta charset="utf-8"><body style="background:#203551;color:white">'
                        '<h1>工程图截图自检</h1><p>素材 · 时间线 · 预览</p></body></html>', encoding="utf-8")
        if not capture_png(page.as_uri(), root / "工程图.png", lambda: False, ready="document.body !== null"):
            raise RuntimeError("Engineering capture cancelled")
        sample = root / "测试素材.mp4"
        subprocess.run([executable("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=2",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                        "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(sample)], check=True, capture_output=True,
                       timeout=60, **hidden_process_options())
        # Exercise the production local HTTP renderer with Chinese, spaces,
        # and URL-reserved characters in its physical Windows output path.
        engineering = root / "中文 空格 #工程图"
        episode = export_episode(engineering, 1, sample, VideoAnalysis(sample,2,[],[]), None,
                                 lambda *_:None, lambda:False, title="工程图自检")
        if episode is None or episode.get("renderBackend") != "browser":
            raise RuntimeError("Production engineering browser rendering failed: " + str(episode))
        if not capture_episode([sample], root / "剪辑器.png", "视频导入截图自检", lambda: False):
            raise RuntimeError("Editor capture cancelled")
        # Verify the shipped interactive HTML template and automatic MP4 path,
        # without loading user projects or making any AI requests.
        import copy,shutil
        from .demo_video import publish_workbench
        from .browser_capture import serve_directory,record_page
        from .dedup.processor import probe
        from urllib.parse import quote
        demo_episode=copy.deepcopy(episode)
        demo_episode['shots'][0]['analysis']['prompt']='冻结包自检：测试分镜提示词'
        demo_episode['shots'][0]['analysisStatus']='complete'
        demo_episode['shots'][0]['clipPath']='clip.mp4'
        shutil.copyfile(sample,engineering/'clip.mp4')
        data=dict(title='HTML工作台自检',episodes=[demo_episode],assets=[],scriptFiles=[],
            steps=[dict(kind='prompt',episode=0,shot=0,start=0,seconds=1),
                   dict(kind='clip',episode=0,shot=0,start=1,seconds=1)],duration=2,
            clipOrigin='程序生成的测试素材')
        public=root/'工作台 中文 #自检';public.mkdir(exist_ok=True)
        demo_page=publish_workbench(public,engineering,data,[sample],lambda:False,lambda *_:None)
        prepare="""(() => {
          if(!window.demoReady)return false;
          document.querySelector('[data-tab="prompt"]').click();
          if(!document.querySelector('#main').textContent.includes('测试分镜提示词'))throw Error('提示词展示失败');
          document.querySelector('[data-tab="flow"]').click();
          return document.querySelector('.flow')!==null;
        })()"""
        with serve_directory(public) as base:
            url=base+'/'+quote(demo_page.name)
            if not capture_png(url,public/'工作台.png',lambda:False,prepare=prepare,ready='window.demoReady===true'):
                raise RuntimeError('Interactive workbench capture cancelled')
            record_page(url,public/'工程演示视频.mp4',2,lambda:False,
                audio_segments=[dict(path=sample,start=1,seconds=1)])
        recorded=probe(public/'工程演示视频.mp4')
        if not recorded.get('has_audio') or abs(recorded['duration']-2)>.3:
            raise RuntimeError('Interactive workbench MP4 audio/video validation failed')
        report['workbench']=dict(html=True,interactiveTabs=True,mp4=True,audio=True,
            duration=recorded['duration'],bytes=(public/'工程演示视频.mp4').stat().st_size)
        from .dedup.self_test import run as check_dedup
        report['dedup']=check_dedup(sample,root)
        report["success"] = True
    except Exception:
        report["error"] = traceback.format_exc()
    (root / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report["success"] else 1

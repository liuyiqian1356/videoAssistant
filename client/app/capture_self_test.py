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
        from .dedup.self_test import run as check_dedup
        report['dedup']=check_dedup(sample,root)
        report["success"] = True
    except Exception:
        report["error"] = traceback.format_exc()
    (root / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report["success"] else 1

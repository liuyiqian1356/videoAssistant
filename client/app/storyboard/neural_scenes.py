from ..process_utils import managed_popen
"""Bounded TransNetV2 inference using the public MIT ONNX export.

Decode at a fixed 25 Hz to preserve timestamps for variable frame rate inputs.
Keep 25 context frames on either side of each 50-frame prediction block.
"""
from pathlib import Path
import hashlib
import subprocess
import tempfile
import threading

from ..media_tools import executable
from ..process_utils import hidden_process_options

MODEL_SHA256 = '43d4e5c404c8ae06f8cb5a196c13bebf739381d432ddb6bd2d9d3a488e77b436'
_model_lock = threading.Lock()
_session = None


def session():
    global _session
    with _model_lock:
        if _session is None:
            import onnxruntime as ort
            model = Path(__file__).resolve().parents[1] / 'assets/models/transnetv2.onnx'
            if not model.is_file():
                raise RuntimeError('缺少 TransNetV2 场景模型')
            if hashlib.sha256(model.read_bytes()).hexdigest() != MODEL_SHA256:
                raise RuntimeError('TransNetV2 场景模型校验失败')
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            options.inter_op_num_threads = 1
            _session = ort.InferenceSession(str(model), sess_options=options,
                                           providers=['CPUExecutionProvider'])
        return _session


def detect(video, report=lambda message: None):
    import numpy as np
    model = session()
    command = [executable('ffmpeg'), '-hide_banner', '-nostdin', '-loglevel', 'error',
               '-i', str(video), '-an', '-vf', 'fps=25,scale=48:27',
               '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1']
    with tempfile.TemporaryFile() as errors:
        process = managed_popen(command, stdout=subprocess.PIPE, stderr=errors,
                                   **hidden_process_options())
        try:
            def frame():
                raw = bytearray()
                while len(raw) < 48*27*3:
                    chunk = process.stdout.read(48*27*3-len(raw))
                    if not chunk:
                        break
                    raw.extend(chunk)
                if not raw:
                    return None
                if len(raw) != 48*27*3:
                    raise RuntimeError('场景检测解码帧不完整')
                return np.frombuffer(raw, dtype=np.uint8).reshape(27, 48, 3)

            first = frame()
            if first is None:
                raise RuntimeError('场景检测未读取到视频帧')
            buffer = [first]*25 + [first]
            ended = False
            offset = 0
            cuts = []
            active = []
            while True:
                while len(buffer) < 100 and not ended:
                    item = frame()
                    if item is None:
                        ended = True
                    else:
                        buffer.append(item)
                valid = min(50, len(buffer)-25)
                if valid <= 0:
                    break
                padded = buffer + [buffer[-1]]*(100-len(buffer))
                logits = model.run(None, {model.get_inputs()[0].name: np.stack(padded)[None]})[0]
                scores = 1/(1+np.exp(-np.clip(logits.reshape(-1)[25:25+valid], -80, 80)))
                for i, score in enumerate(scores):
                    if score > .5:
                        active.append((offset+i, float(score)))
                    elif active:
                        cuts.append((max(active, key=lambda x:x[1])[0]+1)/25)
                        active = []
                offset += valid
                if offset % 1500 == 0:
                    report(f'神经网络场景检测：已分析 {offset/25:.0f} 秒')
                buffer = buffer[valid:]
                if ended and len(buffer) <= 25:
                    break
            if active:
                cuts.append((max(active, key=lambda x:x[1])[0]+1)/25)
            if process.wait(timeout=30):
                errors.seek(0)
                raise RuntimeError('场景检测解码失败：'+errors.read().decode('utf-8', 'replace')[-1500:])
            return cuts
        finally:
            process.stdout.close()
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

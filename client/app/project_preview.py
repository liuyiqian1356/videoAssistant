"""Bounded, silent local shot playback. Decoder work never touches Tk."""
from pathlib import Path
import hashlib
import json
import queue
import threading
import time


def source_path(out, episode):
    candidates = [episode.get('sourceFile'), episode.get('sourcePath')]
    cache = Path(out)/'.delivery-cache'/f'analysis-{episode["episode"]:04d}.json'
    if cache.is_file():
        data = json.loads(cache.read_text(encoding='utf-8'))
        candidates.append(data.get('video_path'))
    for candidate in candidates:
        if not candidate: continue
        path = Path(candidate).expanduser()
        if not path.is_absolute(): path = Path(out)/path
        if path.is_file(): return path.resolve()
    raise ValueError('源视频已移动或缺失，请重新定位原视频')


class ShotPlayer:
    def __init__(self):
        self.frames = queue.Queue(maxsize=2)
        self.generation = 0
        self.stop_event = threading.Event()
        self.paused = threading.Event()
        self.fingerprints = {}

    def stop(self):
        self.stop_event.set()
        self.generation += 1
        self.paused.clear()
        while True:
            try: self.frames.get_nowait()
            except queue.Empty: break

    def toggle_pause(self):
        if self.paused.is_set(): self.paused.clear()
        else: self.paused.set()
        return self.paused.is_set()

    def play(self, path, fingerprint, start_ms, end_ms):
        self.stop()
        token, stop = self.generation, threading.Event()
        self.stop_event = stop
        threading.Thread(target=self._decode, args=(token, stop, Path(path), fingerprint, start_ms, end_ms), daemon=True).start()

    def _put(self, token, kind, value):
        if token != self.generation: return
        try: self.frames.put_nowait((token, kind, value))
        except queue.Full:
            try: self.frames.get_nowait()
            except queue.Empty: pass
            try: self.frames.put_nowait((token, kind, value))
            except queue.Full: pass

    def _decode(self, token, stop, path, fingerprint, start_ms, end_ms):
        cap = None
        try:
            import cv2
            from PIL import Image, ImageOps
            stat = path.stat(); key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns, fingerprint)
            if key not in self.fingerprints:
                digest = hashlib.sha256()
                with path.open('rb') as stream:
                    while block := stream.read(1024*1024):
                        if stop.is_set(): return
                        digest.update(block)
                if digest.hexdigest() != fingerprint:
                    raise ValueError('所选视频与此工程的源视频不一致，请选择原视频')
                self.fingerprints[key] = True
            if stop.is_set(): return
            if end_ms <= start_ms: raise ValueError('镜头时间区间无效')
            cap = cv2.VideoCapture(str(path))
            if not cap.isOpened(): raise ValueError('无法解码源视频，请确认视频格式完整')
            fps = cap.get(cv2.CAP_PROP_FPS) or 25
            cap.set(cv2.CAP_PROP_POS_MSEC, start_ms)
            origin = time.monotonic(); frame_index = 0; decoded = False
            while not stop.is_set():
                if self.paused.is_set():
                    before = time.monotonic()
                    while self.paused.is_set() and not stop.wait(.03): pass
                    origin += time.monotonic()-before
                if stop.is_set(): return
                ok, frame = cap.read()
                if not ok: break
                at = cap.get(cv2.CAP_PROP_POS_MSEC)
                if at < start_ms or (frame_index and at <= last_at):
                    at = start_ms+frame_index*1000/fps
                if at >= end_ms: break
                last_at = at; frame_index += 1
                wait = origin+(at-start_ms)/1000-time.monotonic()
                if wait > 0 and stop.wait(wait): return
                image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                image = ImageOps.contain(image, (480, 230))
                self._put(token, 'frame', image); decoded = True
            if not stop.is_set():
                if not decoded: raise ValueError('该时间区间没有可播放画面')
                self._put(token, 'done', '片段播放结束（无声）')
        except Exception as error:
            if not stop.is_set(): self._put(token, 'error', str(error))
        finally:
            if cap is not None: cap.release()

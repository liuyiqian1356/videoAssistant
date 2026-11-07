"""Generate an isolated FableCut project and capture its actual editor UI."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

from .browser_capture import capture_png
from .fablecut_service import FableCutService
from .media_tools import executable
from .process_utils import hidden_process_options
from .dedup.processor import probe


def capture_episode(pieces: list[Path], target: Path, title: str, should_stop) -> bool:
    if should_stop():
        return False
    if not pieces:
        raise ValueError("没有可导入的切片素材")
    result = subprocess.run(
        [executable("ffprobe"), "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=avg_frame_rate", "-of", "json", str(pieces[0])],
        check=True, capture_output=True, timeout=20, **hidden_process_options(),
    )
    rate = json.loads(result.stdout)["streams"][0].get("avg_frame_rate", "0/1")
    fps = float(Fraction(rate)) if rate not in ("0/0", "0/1") else 30
    media, clips = [], []
    start = 0.0
    for number, piece in enumerate(pieces, start=1):
        if should_stop():
            return False
        info = probe(piece)
        duration = info["duration"]
        media_id = f"segment-{number:03d}"
        name = f"切片 {number:02d}"
        media.append({
            "id": media_id, "name": f"{name}.mp4", "kind": "video", "src": f"/media/{media_id}.mp4",
            "duration": duration, "width": info["width"], "height": info["height"],
            "thumbnailTime": duration / 2,
        })
        tracks = [("video", "V1")]
        if info["has_audio"]:
            tracks.append(("audio", "A1"))
        for kind, track in tracks:
            clips.append({
                "id": f"{track}-{number}", "mediaId": media_id, "kind": kind, "track": track,
                "start": start, "in": 0, "duration": duration,
                "name": name, "linkGroup": media_id,
                "props": {"volume": 0} if kind == "video" else {},
            })
        start += duration

    project = {"name": title, "width": media[0]["width"], "height": media[0]["height"], "fps": fps,
               "revision": 1, "media": media, "clips": clips}
    anchor = start / 2
    prepare = ("typeof state !== 'undefined' && state.connected && "
               f"project.media.length === {len(media)} && "
               f"window.__fablecutScreenshotPrepare({anchor})")
    ready = """(() => {
      const clip = project.clips.find(item => item.kind === "video" && activeAt(item, state.time));
      const frame = clip && runtime.clipEls.get(clip.id);
      if (!frame || frame.readyState < 2 || frame.seeking ||
          Math.abs(frame.currentTime - mediaTimeAt(clip, state.time)) > 0.1 ||
          !project.media.every(item => runtime.mediaAux.get(item.id)?.thumb) ||
          els.binList.querySelectorAll(".bin-item[data-media-id]").length < project.media.length ||
          els.tracks.querySelectorAll(".clip").length < project.clips.length) return false;
      drawFrame(state.time);
      return true;
    })()"""
    with tempfile.TemporaryDirectory(prefix="fablecut-capture-") as folder:
        runtime = Path(folder)
        (runtime / "media").mkdir()
        for piece, item in zip(pieces, media):
            if should_stop():
                return False
            staged_video = runtime / "media" / f'{item["id"]}.mp4'
            try:
                os.link(piece, staged_video)
            except OSError:
                shutil.copyfile(piece, staged_video)
        (runtime / "project.json").write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
        service = FableCutService(runtime)
        try:
            url = service.start()
            return capture_png(url, target, should_stop, prepare=prepare, ready=ready)
        finally:
            service.shutdown()

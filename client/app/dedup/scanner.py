"""Find likely duplicate videos without modifying the source files."""
from __future__ import annotations
from ..process_utils import managed_run

import argparse
import hashlib
import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from ..media_tools import executable
from ..process_utils import hidden_process_options


def extract_frame(video_path: Path, out_image: Path, at_seconds: float) -> None:
    managed_run(
        [executable("ffmpeg"), "-y", "-loglevel", "error", "-ss", str(at_seconds),
         "-i", str(video_path), "-frames:v", "1", str(out_image)],
        check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", **hidden_process_options(),
    )


def hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def perceptual_hash(image_path: Path) -> int:
    image = Image.open(image_path).convert("L").resize((32, 32), Image.Resampling.LANCZOS)
    pixels = np.asarray(image, dtype=float)
    n = 32
    coordinate = np.arange(n)
    matrix = np.cos(np.pi / n * (coordinate + 0.5) * coordinate[:, None])
    low_freq = (matrix @ pixels @ matrix.T)[:8, :8]
    median = np.median(low_freq)
    return int("".join("1" if value > median else "0" for value in low_freq.flat), 2)

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm"}


@dataclass(frozen=True)
class Fingerprint:
    path: str
    duration: float
    hashes: tuple[int, ...]


def file_sha256(path: Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def probe_duration(path: Path) -> float:
    result = managed_run(
        [executable("ffprobe"), "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", **hidden_process_options(),
    )
    duration = float(result.stdout.strip())
    if duration <= 0:
        raise ValueError(f"视频时长无效：{path}")
    return duration


def fingerprint(path: Path, samples: int = 5) -> Fingerprint:
    if samples < 1:
        raise ValueError("samples 必须大于零")
    duration = probe_duration(path)
    # Sample at relative positions, leaving a little room before the end.
    positions = [duration * (i + 1) / (samples + 1) for i in range(samples)]
    hashes = []
    with tempfile.TemporaryDirectory() as directory:
        for i, at in enumerate(positions):
            frame = Path(directory) / f"frame_{i}.png"
            extract_frame(path, frame, at_seconds=at)
            hashes.append(perceptual_hash(frame))
    return Fingerprint(str(path), duration, tuple(hashes))


def compare(a: Fingerprint, b: Fingerprint) -> dict:
    if len(a.hashes) != len(b.hashes):
        raise ValueError("采样帧数不一致")
    distances = [hamming_distance(x, y) for x, y in zip(a.hashes, b.hashes)]
    return {
        "first": a.path, "second": b.path,
        "identical_file": None,
        "classification": "画面相似",
        "duration_difference_ratio": round(abs(a.duration - b.duration) / max(a.duration, b.duration), 4),
        "mean_phash_distance": round(sum(distances) / len(distances), 2),
        "max_phash_distance": max(distances),
        "frame_distances": distances,
    }


def scan(folder: Path, *, samples: int = 5, max_distance: float = 8,
         max_duration_ratio: float = 0.05) -> dict:
    """Return a reviewable report; no file is renamed, moved, or removed."""
    if not folder.is_dir():
        raise ValueError(f"不是目录：{folder}")
    if samples < 1 or not 0 <= max_distance <= 64 or not 0 <= max_duration_ratio <= 1:
        raise ValueError("扫描参数超出范围")
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS)
    items, errors = [], []
    for path in files:
        try:
            items.append(fingerprint(path, samples))
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            errors.append({"path": str(path), "error": str(exc)})
    matches = []
    sha256_by_path: dict[str, str] = {}

    def sha256_for(path: str) -> str:
        if path not in sha256_by_path:
            sha256_by_path[path] = file_sha256(Path(path))
        return sha256_by_path[path]

    from .. import native_core
    candidates=native_core.call('pairs',items=[dict(duration=item.duration,hashes=[str(h) for h in item.hashes]) for item in items],distance=max_distance,ratio=max_duration_ratio)
    pairs=((row['i'],row['j']) for row in candidates) if candidates is not None else ((i,j) for i in range(len(items)) for j in range(i+1,len(items)))
    for i,j in pairs:
        first,second=items[i],items[j]
        if abs(first.duration-second.duration)/max(first.duration,second.duration)>max_duration_ratio:continue
        result=compare(first,second)
        if result['mean_phash_distance']<=max_distance:
            identical_file=sha256_for(first.path)==sha256_for(second.path)
            result['identical_file']=identical_file
            result['classification']='文件完全相同' if identical_file else '画面相似'
            matches.append(result)
    matches.sort(key=lambda x: (x["mean_phash_distance"], x["first"], x["second"]))
    exact_count = sum(match["identical_file"] for match in matches)
    return {
        "scanned": len(items), "samples_per_video": samples,
        "max_mean_phash_distance": max_distance,
        "max_duration_difference_ratio": max_duration_ratio,
        "exact_duplicate_pairs": exact_count,
        "visually_similar_pairs": len(matches) - exact_count,
        "matches": matches, "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="扫描目录中可能重复的视频，生成 JSON 报告")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--output", type=Path, help="报告路径；默认打印到终端")
    parser.add_argument("--samples", type=int, default=5, help="每个视频采样帧数（默认 5）")
    parser.add_argument("--max-distance", type=float, default=8, help="平均 pHash 距离阈值，0 到 64（默认 8）")
    parser.add_argument("--max-duration-ratio", type=float, default=0.05, help="最大时长差比例（默认 0.05）")
    args = parser.parse_args()
    report = scan(args.folder, samples=args.samples, max_distance=args.max_distance,
                  max_duration_ratio=args.max_duration_ratio)
    data = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(data + "\n", encoding="utf-8")
        print(f"已扫描 {report['scanned']} 个视频，发现 {len(report['matches'])} 对疑似重复，报告：{args.output}")
    else:
        print(data)


if __name__ == "__main__":
    main()

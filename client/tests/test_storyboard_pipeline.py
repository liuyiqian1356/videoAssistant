"""Builds a real synthetic test video (two color scenes with burned-in
text, plus a real macOS-synthesized speech track) and runs the actual
analyze_video() pipeline against it end to end -- real scene detection,
real RapidOCR, real faster-whisper transcription. No mocks: this is the
one module in this project where the "real" dependencies (ffmpeg, OCR
models, a speech model) were all available on the dev machine, so there
was no excuse not to run it for real.

Run: python3 tests/test_storyboard_pipeline.py
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw

from app.storyboard.pipeline import analyze_video


def make_scene_image(path: Path, color, text: str, size=(320, 240)):
    img = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(img)
    draw.text((40, 100), text, fill="white")
    img.save(path)


def run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def make_test_video(out_path: Path, workdir: Path):
    red = workdir / "red.png"
    blue = workdir / "blue.png"
    make_scene_image(red, (200, 30, 30), "SCENE ONE")
    make_scene_image(blue, (30, 30, 200), "SCENE TWO")

    clip1 = workdir / "clip1.mp4"
    clip2 = workdir / "clip2.mp4"
    for img, clip in [(red, clip1), (blue, clip2)]:
        run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-loop", "1", "-i", str(img), "-t", "2", "-r", "25",
                "-pix_fmt", "yuv420p", "-vf", "scale=320:240",
                str(clip),
            ]
        )

    concat_list = workdir / "concat.txt"
    concat_list.write_text(f"file '{clip1}'\nfile '{clip2}'\n")
    video_noaudio = workdir / "video_noaudio.mp4"
    run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(concat_list),
            "-c", "copy", str(video_noaudio),
        ]
    )

    speech_aiff = workdir / "speech.aiff"
    run(["say", "-o", str(speech_aiff), "Scene one shows a red background. Scene two shows a blue background."])

    run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", str(video_noaudio), "-i", str(speech_aiff),
            "-c:v", "copy", "-c:a", "aac", "-shortest",
            str(out_path),
        ]
    )


def main():
    with tempfile.TemporaryDirectory() as td:
        workdir = Path(td)
        video_path = workdir / "test_video.mp4"
        make_test_video(video_path, workdir)
        print("test video built:", video_path, video_path.stat().st_size, "bytes")

        frames_dir = workdir / "frames"
        progress_log = []
        analysis = analyze_video(
            video_path,
            frames_dir,
            whisper_model_size="tiny",
            on_progress=lambda msg: progress_log.append(msg),
        )

        print("progress log:", progress_log)
        print("duration:", analysis.duration)
        print("scenes found:", len(analysis.scenes))
        for s in analysis.scenes:
            print(f"  scene {s.index}: {s.start:.2f}-{s.end:.2f}  ocr={s.ocr_text!r}")
        print("transcript segments:", len(analysis.transcript))
        for seg in analysis.transcript:
            print(f"  [{seg.start:.2f}-{seg.end:.2f}] {seg.text!r}")

        # --- assertions ---
        assert len(analysis.scenes) >= 2, f"expected at least 2 scenes, got {len(analysis.scenes)}"
        assert 3.5 < analysis.duration < 4.5, f"unexpected duration {analysis.duration}"

        first_half_text = " ".join(s.ocr_text for s in analysis.scenes if s.start < 2.0).upper()
        second_half_text = " ".join(s.ocr_text for s in analysis.scenes if s.start >= 2.0).upper()
        assert "ONE" in first_half_text, f"expected 'ONE' in first-half OCR text, got {first_half_text!r}"
        assert "TWO" in second_half_text, f"expected 'TWO' in second-half OCR text, got {second_half_text!r}"

        full_transcript = " ".join(seg.text for seg in analysis.transcript).lower()
        assert "red" in full_transcript, f"expected 'red' in transcript, got {full_transcript!r}"
        assert "blue" in full_transcript, f"expected 'blue' in transcript, got {full_transcript!r}"

        print("\nALL ASSERTIONS PASSED")


if __name__ == "__main__":
    main()

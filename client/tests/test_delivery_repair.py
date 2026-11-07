import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import works
from app.delivery_repair import Journal, pending_count, repair_pending, record_episode, save_analysis
from app.storyboard.models import VideoAnalysis


class RepairTests(unittest.TestCase):
    def setup_work(self, root):
        source = root / "输入"
        output = root / "输出" / "新剧名"
        source.mkdir()
        output.mkdir(parents=True)
        video = source / "1.mp4"
        video.write_bytes(b"source")
        request = works.WorkRequest(source, output.parent, "新剧名", generated_synopsis="新的简介")
        return request, Journal(output / ".delivery-state.json", request), video

    def test_only_failed_poster_retries_and_success_clears_pending(self):
        with tempfile.TemporaryDirectory() as folder:
            request, journal, video = self.setup_work(Path(folder))
            journal.record("video:1", "video", "成功成片", number=1, video=video)
            journal.record("poster", "poster", "AI海报", error="timeout")
            with patch("app.storyboard.package_assets.export_poster") as poster, \
                    patch.object(works, "process_video", side_effect=AssertionError("must not reprocess video")), \
                    patch("app.ai_storyboard.work_title.generate_work_identity", side_effect=AssertionError("must keep title")):
                self.assertEqual(repair_pending(journal.path, lambda *_: None), 0)
                self.assertTrue(poster.call_args.kwargs["force"])
                self.assertTrue(poster.call_args.kwargs["require_ai"])
            self.assertEqual(pending_count([journal.path]), 0)

    def test_failure_survives_reopen_and_next_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            _, journal, _ = self.setup_work(Path(folder))
            journal.record("poster", "poster", "海报", error="initial failure")
            with patch("app.storyboard.package_assets.export_poster", side_effect=RuntimeError("still unavailable")):
                self.assertEqual(repair_pending(journal.path, lambda *_: None), 1)
            self.assertIn("still unavailable", Journal(journal.path).failures[0][1]["error"])
            with patch("app.storyboard.package_assets.export_poster"):
                self.assertEqual(repair_pending(journal.path, lambda *_: None), 0)

    def test_browser_only_failure_keeps_completed_visual_analysis(self):
        with tempfile.TemporaryDirectory() as folder:
            _, journal, video = self.setup_work(Path(folder))
            root = journal.path.parent / "AI分镜工程图"
            root.mkdir()
            episode = {"episode":1,"shots":[{"analysisStatus":"complete","analysis":{"shot_summary":"已完成描述"}}],
                       "renderError":"页面未加载"}
            record_episode(journal,1,video,episode)
            save_analysis(VideoAnalysis(video,1,[],[]), journal.path.parent/".delivery-cache/analysis-0001.json")
            repaired = dict(episode)
            repaired.pop("renderError")
            with patch("app.ai_storyboard.routing.vision_client", side_effect=AssertionError("do not rebill vision")), \
                    patch("app.storyboard.workbench.export_episode", return_value=repaired) as render, \
                    patch("app.storyboard.workbench.export_index"):
                self.assertEqual(repair_pending(journal.path,lambda *_:None),0)
                self.assertEqual(render.call_args.kwargs["previous"],episode)

    def test_editor_reuses_completed_slices(self):
        with tempfile.TemporaryDirectory() as folder:
            _, journal, video = self.setup_work(Path(folder))
            journal.record("slices:1","slices","已完成切片",number=1,video=video,pieces=[video])
            journal.record("editor:1","editor","截图",number=1,video=video,error="browser failed")
            with patch.object(works,"slice_video",side_effect=AssertionError("must reuse slices")), \
                    patch("app.fablecut_capture.capture_episode",return_value=True) as capture:
                self.assertEqual(repair_pending(journal.path,lambda *_:None),0)
                self.assertEqual(capture.call_args.args[0],[video.resolve()])

    def test_stop_leaves_failed_steps_pending(self):
        with tempfile.TemporaryDirectory() as folder:
            _, journal, _ = self.setup_work(Path(folder))
            journal.record("poster","poster","海报",error="failed")
            with patch("app.storyboard.package_assets.export_poster") as poster:
                self.assertEqual(repair_pending(journal.path,lambda *_:None,lambda:True),1)
                poster.assert_not_called()

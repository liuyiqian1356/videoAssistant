import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import process_utils
from app.dedup import processor


class BackgroundProcessTests(unittest.TestCase):
    def test_windows_probe_hides_console_and_retains_captured_errors(self):
        startup = SimpleNamespace(dwFlags=8, wShowWindow=1)
        result = SimpleNamespace(stdout='{"format":{"duration":"2.0"},"streams":[{"codec_type":"video","width":320,"height":240}]}')
        with patch.object(process_utils.sys, "platform", "win32"), \
                patch.object(subprocess, "STARTUPINFO", return_value=startup, create=True), \
                patch.object(subprocess, "STARTF_USESHOWWINDOW", 1, create=True), \
                patch.object(subprocess, "SW_HIDE", 0, create=True), \
                patch.object(subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True), \
                patch.object(processor, "executable", return_value="ffprobe.exe"), \
                patch.object(processor.subprocess, "run", return_value=result) as run:
            self.assertEqual(processor.probe(Path("input.mp4"))["duration"], 2)
        options = run.call_args.kwargs
        self.assertEqual(options["creationflags"], 0x08000000)
        self.assertEqual(options["startupinfo"].dwFlags, 9)
        self.assertEqual(options["startupinfo"].wShowWindow, 0)
        self.assertTrue(options["capture_output"])
        self.assertTrue(options["check"])

    def test_other_platforms_keep_native_process_behavior(self):
        for platform in ("darwin", "linux"):
            with patch.object(process_utils.sys, "platform", platform):
                self.assertEqual(process_utils.hidden_process_options(), {})

    def test_background_output_and_failure_remain_available(self):
        result = subprocess.run([sys.executable, "-c", "import sys; print('progress'); print('details', file=sys.stderr); sys.exit(7)"],
                                capture_output=True, text=True, **process_utils.hidden_process_options())
        self.assertEqual(result.returncode, 7)
        self.assertIn("progress", result.stdout)
        self.assertIn("details", result.stderr)


if __name__ == "__main__":
    unittest.main()

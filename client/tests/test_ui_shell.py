"""Exercise lazy navigation, default delivery options and clean timer shutdown."""
import os
import sys
import unittest

@unittest.skipUnless(sys.platform in ('darwin', 'win32') or os.environ.get('DISPLAY'), 'requires Tk display')
class ShellSmokeTests(unittest.TestCase):
    def test_navigation_defaults_and_shutdown(self):
        import tkinter as tk
        from app.ui import theme
        from app.ui.shell import Shell
        root = tk.Tk()
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda *args: errors.append(args)
        try:
            theme.apply(root)
            shell = Shell(root)
            self.assertEqual(shell._current, 'home')
            for key in shell._nav:
                shell._nav[key].invoke()
                root.update_idletasks()
                self.assertEqual(shell._current, key)
            work = shell._pages['single']
            self.assertTrue(work.board_var.get())
            self.assertTrue(work.engineering_var.get())
            self.assertFalse(work.editor_capture_var.get())
            self.assertTrue(work.poster_var.get())
            self.assertFalse(work.clips_var.get())
            self.assertFalse(work.report_var.get())
            self.assertTrue(work.workbench_var.get())
            self.assertFalse(work.demo_video_var.get())
            work.filter_var.set('some other work')
            shell.shutdown()
            self.assertTrue(work._closed)
            root.update()
            self.assertEqual(errors, [])
        finally:
            root.destroy()

    def test_scan_runs_off_ui_thread_and_ignores_changed_directory(self):
        import tkinter as tk
        import threading
        from unittest.mock import patch
        from app.ui.source_scan_panel import SourceScanPanel
        entered, release, finished = (threading.Event() for _ in range(3))
        root = tk.Tk()
        root.withdraw()
        panel = SourceScanPanel(root, lambda *args: None, lambda *args: None)
        def slow_scan(path):
            self.assertNotEqual(threading.current_thread(), threading.main_thread())
            entered.set()
            release.wait(2)
            return []
        try:
            with patch('app.ui.source_scan_panel.scan', side_effect=slow_scan):
                original_put = panel._scan_results.put
                def put(value):
                    original_put(value)
                    finished.set()
                panel._scan_results.put = put
                panel.root_var.set('/tmp/first-source')
                panel.refresh()
                self.assertTrue(entered.wait(1))
                root.update_idletasks()
                panel.root_var.set('/tmp/second-source')
                release.set()
                self.assertTrue(finished.wait(2))
                panel._poll_scan()
                self.assertIn('目录已变更', panel.status_var.get())
                self.assertEqual(panel.series, [])
        finally:
            release.set()
            panel.shutdown()
            root.destroy()

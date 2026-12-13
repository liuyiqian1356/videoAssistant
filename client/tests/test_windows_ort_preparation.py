import importlib.util
from pathlib import Path
import unittest
spec=importlib.util.spec_from_file_location('prepare_ort',Path(__file__).resolve().parents[1]/'tools/prepare_ort_windows.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class OrtPreparationTests(unittest.TestCase):
    def test_correct_distribution_is_idempotent(self):
        self.assertEqual(module.plan({'onnxruntime-directml':module.VERSION}),[])
    def test_shared_namespace_conflict_requires_cleanup_before_install(self):
        commands=module.plan({'onnxruntime':'1.24.4','onnxruntime-directml':module.VERSION})
        self.assertIn('uninstall',commands[0]);self.assertIn('onnxruntime-gpu',commands[0]);self.assertIn('--no-deps',commands[1]);self.assertIn('onnxruntime-directml=='+module.VERSION,commands[1])
    def test_windows_build_normalizes_after_last_pip_install(self):
        text=(Path(__file__).resolve().parents[1]/'build_windows.bat').read_text(encoding='utf-8')
        self.assertLess(text.index('pip install -r requirements.txt'),text.index('prepare_ort_windows.py'))
        self.assertLess(text.index('prepare_ort_windows.py'),text.index('PyInstaller --'))

import json,tempfile,unittest,zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tools.package_windows_portable import build

class PortableTests(unittest.TestCase):
    def fixture(self,root):
        folder=root/'videoAssistant-9.2.3-portable';(folder/'_internal/cv2').mkdir(parents=True)
        (folder/'videoAssistant-9.2.3-portable.exe').write_bytes(b'MZfixture')
        (folder/'_internal/cv2/cv2.pyd').write_bytes(b'extension fixture')
        for name in ('THIRD_PARTY_NOTICES.txt','FFmpeg-GPLv3-LICENSE.txt','ffmpeg-build-info.txt'):(root/name).write_text('license')
        return folder
    def test_directory_runtime_and_manifest_are_in_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.fixture(Path(tmp))
            def run(command,**kwargs):
                if command[0]=='cmd.exe':return SimpleNamespace(returncode=0)
                Path(command[-1],'result.json').write_text(json.dumps(dict(success=True,opencv='fixture',onnxruntime='fixture',dedup=dict(cancelPreservesOutput=True,outputs=[{}, {}, {}]))))
                return SimpleNamespace(returncode=0)
            with patch('tools.package_windows_portable.subprocess.run',side_effect=run):archive=build(folder,'9.2.3')
            with zipfile.ZipFile(archive) as z:
                self.assertIsNone(z.testzip())
                self.assertIn(folder.name+'/_internal/cv2/cv2.pyd',z.namelist())
                self.assertIn('_internal/cv2/cv2.pyd',z.read(folder.name+'/SHA256SUMS.txt').decode())
    def test_failed_startup_never_produces_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=self.fixture(root)
            with patch('tools.package_windows_portable.subprocess.run',return_value=SimpleNamespace(returncode=1)):
                with self.assertRaisesRegex(ValueError,'self-test failed'):build(folder,'9.2.3')
            self.assertFalse((root/'videoAssistant-9.2.3-portable-win64.zip').exists())

    def test_missing_frozen_dedup_result_rejects_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=self.fixture(root)
            def incomplete(command,**kwargs):
                Path(command[-1],'result.json').write_text(json.dumps(dict(success=True,opencv='fixture',onnxruntime='fixture')))
                return SimpleNamespace(returncode=0)
            with patch('tools.package_windows_portable.subprocess.run',side_effect=incomplete):
                with self.assertRaisesRegex(ValueError,'dedup self-test missing'):build(folder,'9.2.3')
            self.assertFalse((root/'videoAssistant-9.2.3-portable-win64.zip').exists())

import ctypes
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import browser_capture, process_utils


class BrowserRuntimeTests(unittest.TestCase):
    def test_frozen_windows_uses_private_browser(self):
        with tempfile.TemporaryDirectory() as folder:
            browser = Path(folder) / "chromium/chrome-headless-shell.exe"
            browser.parent.mkdir()
            browser.touch()
            with patch.object(browser_capture.sys, "platform", "win32"), \
                    patch.object(browser_capture.sys, "frozen", True, create=True), \
                    patch.object(browser_capture.sys, "_MEIPASS", folder, create=True):
                self.assertEqual(browser_capture._browser(), str(browser))

    def test_child_path_excludes_frozen_libraries_without_mutating_parent(self):
        with tempfile.TemporaryDirectory() as folder:
            original = {"PATH": os.pathsep.join([folder, str(Path(folder) / "libs"), "/usr/bin"])}
            with patch.object(browser_capture.sys, "frozen", True, create=True), \
                    patch.object(browser_capture.sys, "_MEIPASS", folder, create=True), \
                    patch.object(browser_capture, "_node_environment", side_effect=lambda: original.copy()):
                self.assertEqual(browser_capture._browser_environment()["PATH"], "/usr/bin")
                self.assertIn(folder, original["PATH"])

    def test_dll_search_directory_is_restored_even_when_launch_fails(self):
        def get_directory(size, buffer):
            if buffer is not None:
                buffer.value = "C:\\frozen"
            return len("C:\\frozen")
        kernel = SimpleNamespace(GetDllDirectoryW=Mock(side_effect=get_directory), SetDllDirectoryW=Mock(return_value=1))
        with patch.object(process_utils.sys, "platform", "win32"), \
                patch.object(process_utils.sys, "frozen", True, create=True), \
                patch.object(ctypes, "windll", SimpleNamespace(kernel32=kernel), create=True), \
                patch.object(process_utils.subprocess, "Popen", side_effect=OSError("launch failed")):
            with self.assertRaisesRegex(OSError, "launch failed"):
                process_utils.external_popen(["browser.exe"])
        self.assertEqual([call.args for call in kernel.SetDllDirectoryW.call_args_list], [(None,), ("C:\\frozen",)])

    def test_capture_lock_is_released_on_failure(self):
        with patch.object(browser_capture, "_capture_png", side_effect=RuntimeError("failure")):
            with self.assertRaises(RuntimeError):
                browser_capture.capture_png("url", Path("out.png"), lambda: False, ready="true")
        self.assertFalse(browser_capture._CAPTURE_LOCK.locked())

    def test_chromium_port_file_lock_partial_write_and_connection_retry(self):
        import subprocess
        from app.fablecut_service import _node_executable
        code=browser_capture._CAPTURE.split('  const launchDeadline=',1)[1].split('  const socket =',1)[0]
        code='  const launchDeadline='+code
        script=r'''
let reads=0,requests=0;
const fs={readFileSync:()=>{reads++;if(reads===1){const e=Error('locked');e.code='EBUSY';throw e}return reads===2?'':'9222\n';}};
const portFile='fixture',sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const fetch=async()=>{requests++;if(requests===1)throw TypeError('fetch failed');return {ok:true,json:async()=>({webSocketDebuggerUrl:'ws://fixture'})};};
(async()=>{
'''+code+r'''
if(reads!==4||requests!==2||target.webSocketDebuggerUrl!=='ws://fixture')throw Error('startup retries failed');
})().catch(e=>{console.error(e);process.exit(1)});
'''
        result=subprocess.run([_node_executable(),'-e',script],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_local_media_server_supports_seek_and_rejects_invalid_ranges(self):
        import urllib.request, urllib.error
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);(folder/'中文.mp4').write_bytes(bytes(range(100)))
            with browser_capture.serve_directory(folder) as base:
                from urllib.parse import quote
                url=base+'/'+quote('中文.mp4')
                for value,expected in [('bytes=20-29',bytes(range(20,30))),('bytes=95-',bytes(range(95,100))),('bytes=-5',bytes(range(95,100)))]:
                    with self.subTest(value=value), urllib.request.urlopen(urllib.request.Request(url,headers={'Range':value}),timeout=3) as response:
                        self.assertEqual(response.status,206);self.assertEqual(response.read(),expected);self.assertEqual(response.headers['Accept-Ranges'],'bytes')
                for value in ('bytes=100-','bytes=8-3','bytes=-0','bytes=0-2,4-6'):
                    with self.subTest(value=value), self.assertRaises(urllib.error.HTTPError) as error:
                        urllib.request.urlopen(urllib.request.Request(url,headers={'Range':value}),timeout=3)
                    self.assertEqual(error.exception.code,416)

"""Capture local delivery pages using a private Chromium runtime and Node."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import threading
import datetime
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image

from .fablecut_service import _node_environment, _node_executable
from .process_utils import hidden_process_options, external_popen

_CAPTURE_LOCK = threading.Lock()


_CAPTURE = r"""
const fs = require("node:fs");
const [portFile, url, prepare, ready, output, fullPage] = process.argv.slice(1);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
let stage = "启动浏览器调试连接";

async function capture() {
  console.error("截图阶段：" + stage);
  if (typeof WebSocket !== "function") throw new Error("截图需要内置 Node.js 运行时或 Node.js 22+");
  while (!fs.existsSync(portFile)) await sleep(100);
  const port = fs.readFileSync(portFile, "utf8").split("\n")[0];
  const target = await fetch("http://127.0.0.1:" + port + "/json/new?about:blank",
                             {method: "PUT"}).then(r => r.json());
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, {once: true});
    socket.addEventListener("error", reject, {once: true});
  });
  try {
    let id = 0;
    const pending = new Map();
    socket.addEventListener("message", event => {
      const message = JSON.parse(event.data);
      const request = pending.get(message.id);
      if (!request) return;
      pending.delete(message.id);
      if (message.error) request.reject(new Error(message.error.message));
      else request.resolve(message.result);
    });
    const call = (method, params = {}) => new Promise((resolve, reject) => {
      pending.set(++id, {resolve, reject});
      socket.send(JSON.stringify({id, method, params}));
    });
    const evaluate = async expression => {
      const result = await call("Runtime.evaluate", {expression, returnByValue: true});
      if (result.exceptionDetails) throw new Error(result.exceptionDetails.text + " / " + expression.slice(0, 80));
      return result.result.value;
    };
    const waitFor = async (expression, label) => {
      stage = label;
      console.error("截图阶段：" + stage);
      const deadline = Date.now() + 25000;
      while (Date.now() < deadline) {
        if (await evaluate(expression)) return;
        await sleep(150);
      }
      const state = await evaluate(`JSON.stringify({url:location.href,state:document.readyState,
        images:Array.from(document.images).filter(i=>!i.complete||!i.naturalWidth).map(i=>i.src),
        videos:Array.from(document.querySelectorAll('video')).map(v=>({src:v.currentSrc,ready:v.readyState,error:v.error?.message}))})`);
      throw new Error(label + "：" + state);
    };

    await call("Emulation.setDeviceMetricsOverride", {
      width: 1472, height: 1050, deviceScaleFactor: 1, mobile: false
    });
    const page = await call("Page.navigate", {url});
    if (page.errorText) throw new Error(page.errorText);
    await waitFor("location.href === new URL(" + JSON.stringify(url) + ").href" +
                  " && document.readyState === 'complete'", "页面未加载");
    if (prepare) await waitFor(prepare, "剪辑工程未就绪");
    await waitFor(ready, "截图所需的素材或预览未就绪");
    const options = {format: "png", captureBeyondViewport: fullPage === "1"};
    if (options.captureBeyondViewport) {
      const {cssContentSize} = await call("Page.getLayoutMetrics");
      options.clip = {x: 0, y: 0, width: Math.max(1472, Math.ceil(cssContentSize.width)),
                      height: Math.max(1050, Math.ceil(cssContentSize.height)), scale: 1};
    }
    stage = "生成 PNG";
    console.error("截图阶段：" + stage);
    const image = await call("Page.captureScreenshot", options);
    fs.writeFileSync(output, Buffer.from(image.data, "base64"));
  } finally {
    socket.close();
  }
}

capture().catch(error => { console.error("失败阶段：" + stage + "；" + error.message); process.exit(1); });
"""


@contextmanager
def serve_directory(root):
    """Serve an explicit output tree on loopback, avoiding Windows file:// and mapped-drive restrictions."""
    class QuietHandler(SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *_args):
            pass

        def list_directory(self, _path):
            self.send_error(403)
            return None

    class CaptureHTTPServer(ThreadingHTTPServer):
        request_queue_size = 64
        daemon_threads = True

    server = CaptureHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(Path(root).resolve())))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _browser() -> str:
    if sys.platform == "win32":
        roots = []
        if getattr(sys, "_MEIPASS", None):
            roots.append(Path(sys._MEIPASS) / "chromium")
        roots.append(Path(__file__).resolve().parents[1] / "vendor/chromium/win64")
        for root in roots:
            candidate = root / "chrome-headless-shell.exe"
            if candidate.is_file():
                return str(candidate)
        if getattr(sys, "frozen", False):
            raise FileNotFoundError("内置 Chromium 截图内核缺失，请重新安装完整版本。")
    names = ("msedge", "google-chrome", "chromium", "chromium-browser")
    paths = [Path(found) for name in names if (found := shutil.which(name))]
    if sys.platform == "darwin":
        paths.extend(Path(base) / f"{name}.app/Contents/MacOS/{name}"
                     for base in ("/Applications", Path.home() / "Applications")
                     for name in ("Microsoft Edge", "Google Chrome", "Chromium"))
    elif sys.platform == "win32":
        paths.extend(Path(os.environ[key]) / relative
                     for key in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")
                     if os.environ.get(key)
                     for relative in ("Microsoft/Edge/Application/msedge.exe",
                                      "Google/Chrome/Application/chrome.exe"))
    for path in paths:
        if path.is_file():
            return str(path)
    raise FileNotFoundError("截图需要 Microsoft Edge、Google Chrome 或 Chromium。")


def capture_png(url, target, should_stop, *, ready, prepare="", full_page=False):
    # Engineering and editor screenshots can be requested concurrently. Keep
    # their browser lifetimes separate to avoid exhausting a Windows VM's RAM.
    while not _CAPTURE_LOCK.acquire(timeout=.2):
        if should_stop():
            return False
    try:
        return _capture_png(url, target, should_stop, ready=ready, prepare=prepare, full_page=full_page)
    finally:
        _CAPTURE_LOCK.release()


def _browser_environment():
    env = _node_environment()
    if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
        root = Path(sys._MEIPASS).resolve()
        paths = []
        for entry in env.get("PATH", "").split(os.pathsep):
            if not entry:
                continue
            try:
                if Path(entry.strip('"')).resolve().is_relative_to(root):
                    continue
            except (OSError, ValueError):
                pass
            paths.append(entry)
        env["PATH"] = os.pathsep.join(paths)
    return env


def _capture_png(url, target, should_stop, *, ready, prepare="", full_page=False):
    """Return False on cancellation. Publish the PNG only after validating it."""
    if should_stop():
        return False
    browser, node = _browser(), _node_executable()
    with tempfile.TemporaryDirectory(prefix="video-capture-", ignore_cleanup_errors=True) as folder:
        profile = Path(folder) / "browser"
        port_file = profile / "DevToolsActivePort"
        image_path = Path(folder) / "capture.png"
        with (Path(folder) / "capture.log").open("w+", encoding="utf-8", errors="replace") as log, \
                (Path(folder) / "browser.log").open("w+", encoding="utf-8", errors="replace") as browser_log:
            chrome = external_popen(
                [browser, "--headless=new", "--disable-background-networking", "--no-first-run",
                 "--no-default-browser-check", "--disable-gpu", "--log-level=2",
                 "--autoplay-policy=no-user-gesture-required", "--remote-debugging-port=0",
                 f"--user-data-dir={profile}", "about:blank"],
                env=_browser_environment(), stdin=subprocess.DEVNULL, stdout=browser_log, stderr=browser_log,
                **hidden_process_options(),
            )
            worker = None
            try:
                worker = external_popen(
                    [node, "-e", _CAPTURE, "--", str(port_file), url, prepare, ready,
                     str(image_path), str(int(full_page))],
                    env=_browser_environment(), stdin=subprocess.DEVNULL, stdout=log, stderr=log, **hidden_process_options(),
                )
                deadline = time.monotonic() + 65
                while worker.poll() is None:
                    if should_stop():
                        return False
                    if chrome.poll() is not None:
                        raise RuntimeError(f"截图浏览器提前退出，退出码 {chrome.returncode}")
                    if time.monotonic() >= deadline:
                        raise RuntimeError("等待截图超时")
                    time.sleep(0.15)
                if worker.returncode:
                    log.seek(0)
                    raise RuntimeError(log.read().strip() or "浏览器截图失败")
                if should_stop():
                    return False
                with Image.open(image_path) as image:
                    if image.format != "PNG" or image.width < 1472 or image.height < 1050:
                        raise RuntimeError(f"浏览器返回的 PNG 尺寸异常：{image.width}×{image.height}")
                    image.verify()
                target.parent.mkdir(parents=True, exist_ok=True)
                temp = tempfile.NamedTemporaryFile(dir=target.parent, delete=False)
                pending = Path(temp.name)
                try:
                    with temp:
                        with image_path.open("rb") as source:
                            shutil.copyfileobj(source, temp)
                    pending.replace(target)
                finally:
                    pending.unlink(missing_ok=True)
                return True
            except Exception as exc:
                details = []
                for stream in (browser_log, log):
                    stream.flush()
                    stream.seek(0)
                    details.append(stream.read()[-3000:].strip())
                report = (f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}\n"
                          f"Browser: {browser}\n{exc}\n" + "\n".join(details) + "\n\n")
                diagnostic = target.parent / ".browser-capture-errors.log"
                try:
                    diagnostic.parent.mkdir(parents=True, exist_ok=True)
                    with diagnostic.open("a", encoding="utf-8") as output:
                        output.write(report)
                    hint = f"；诊断日志：{diagnostic}"
                except OSError:
                    hint = ""
                detail = next((item for item in reversed(details) if item), "")
                raise RuntimeError(f"{exc}；{detail[-1000:]}{hint}") from exc
            finally:
                for process in (worker, chrome):
                    if process is not None and process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()

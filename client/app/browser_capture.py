"""Capture a local page using an installed Chromium browser and the bundled Node."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image

from .fablecut_service import _node_environment, _node_executable
from .process_utils import hidden_process_options


_CAPTURE = r"""
const fs = require("node:fs");
const [portFile, url, prepare, ready, output, fullPage] = process.argv.slice(1);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function capture() {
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
      return result.result.value;
    };
    const waitFor = async (expression, label) => {
      const deadline = Date.now() + 25000;
      while (Date.now() < deadline) {
        if (await evaluate(expression)) return;
        await sleep(150);
      }
      throw new Error(label);
    };

    await call("Emulation.setDeviceMetricsOverride", {
      width: 1472, height: 1050, deviceScaleFactor: 1, mobile: false
    });
    const page = await call("Page.navigate", {url});
    if (page.errorText) throw new Error(page.errorText);
    await waitFor("location.href === " + JSON.stringify(url) +
                  " && document.readyState === 'complete'", "页面未加载");
    if (prepare) await waitFor(prepare, "剪辑工程未就绪");
    await waitFor(ready, "截图所需的素材或预览未就绪");
    const options = {format: "png", captureBeyondViewport: fullPage === "1"};
    if (options.captureBeyondViewport) {
      const {cssContentSize} = await call("Page.getLayoutMetrics");
      options.clip = {x: 0, y: 0, width: cssContentSize.width,
                      height: cssContentSize.height, scale: 1};
    }
    const image = await call("Page.captureScreenshot", options);
    fs.writeFileSync(output, Buffer.from(image.data, "base64"));
  } finally {
    socket.close();
  }
}

capture().catch(error => { console.error(error.message); process.exit(1); });
"""


def _browser() -> str:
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
    """Return False on cancellation. Publish the PNG only after validating it."""
    if should_stop():
        return False
    browser, node = _browser(), _node_executable()
    with tempfile.TemporaryDirectory(prefix="video-capture-", ignore_cleanup_errors=True) as folder:
        profile = Path(folder) / "browser"
        port_file = profile / "DevToolsActivePort"
        image_path = Path(folder) / "capture.png"
        with (Path(folder) / "capture.log").open("w+", encoding="utf-8") as log:
            chrome = subprocess.Popen(
                [browser, "--headless=new", "--disable-background-networking", "--no-first-run",
                 "--no-default-browser-check", "--remote-debugging-port=0",
                 f"--user-data-dir={profile}", "about:blank"],
                env=_node_environment(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                **hidden_process_options(),
            )
            worker = None
            try:
                worker = subprocess.Popen(
                    [node, "-e", _CAPTURE, "--", str(port_file), url, prepare, ready,
                     str(image_path), str(int(full_page))],
                    env=_node_environment(), stdout=log, stderr=log, **hidden_process_options(),
                )
                deadline = time.monotonic() + 65
                while worker.poll() is None:
                    if should_stop():
                        return False
                    if chrome.poll() is not None:
                        raise RuntimeError("截图浏览器提前退出")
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
                        raise RuntimeError("浏览器返回的 PNG 尺寸异常")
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
            finally:
                for process in (worker, chrome):
                    if process is not None and process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()

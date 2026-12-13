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
  const launchDeadline=Date.now()+12000;
  let target, launchError='调试端口文件尚未就绪';
  while (Date.now()<launchDeadline) {
    try {
      const port=fs.readFileSync(portFile,'utf8').split('\n')[0].trim();
      if (!/^\d+$/.test(port) || Number(port)<1 || Number(port)>65535) {
        launchError='调试端口文件仍在写入';
      } else {
        const response=await fetch('http://127.0.0.1:'+port+'/json/new?about:blank',
          {method:'PUT',signal:AbortSignal.timeout(Math.max(1,Math.min(3000,launchDeadline-Date.now())))});
        if (!response.ok) throw Error('调试服务HTTP '+response.status);
        const value=await response.json();
        if (!value.webSocketDebuggerUrl) throw Error('调试服务尚未返回页面连接');
        target=value;break;
      }
    } catch(error) {
      if (error.code && !['ENOENT','EBUSY','EPERM','EACCES'].includes(error.code)) throw error;
      launchError=(error.code ? error.code+': ' : '')+error.message;
    }
    await sleep(100);
  }
  if (!target) throw Error('浏览器调试连接12秒内未就绪；最后原因：'+launchError);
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
      clearTimeout(request.timer);
      if (message.error) request.reject(new Error(stage+'：'+message.error.message));
      else request.resolve(message.result);
    });
    const call = (method, params = {}) => new Promise((resolve, reject) => {
      const requestId=++id;
      const timer=setTimeout(()=>{pending.delete(requestId);reject(Error(stage+'：'+method+' 15秒内无响应'))},15000);
      pending.set(requestId, {resolve, reject, timer});
      socket.send(JSON.stringify({id:requestId, method, params}));
    });
    const evaluate = async expression => {
      const result = await call("Runtime.evaluate", {expression, returnByValue: true});
      if (result.exceptionDetails) throw new Error((result.exceptionDetails.exception?.description || result.exceptionDetails.text) + " / " + expression.slice(0, 80));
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
    const width = options.clip?.width || 1472, height = options.clip?.height || 1050;
    console.error(`截图尺寸：${width}×${height}，约${Math.ceil(width*height*4/1048576)}MB原始像素`);
    if (width*height>60000000) throw Error('截图超过6000万像素，转本地概览渲染');
    const tiles=[];
    for(let y=0;y<height;y+=2048){
      const h=Math.min(2048,height-y);
      stage=`生成PNG分块 y=${y}，${width}×${h}`;
      console.error('截图阶段：'+stage);
      const opts={...options};
      if(options.clip)opts.clip={x:0,y,width,height:h,scale:1};
      let timer,image;
      try{
        image=await Promise.race([
          call('Page.captureScreenshot',opts),
          new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error(stage+' 超时（12秒）：浏览器未返回截图数据，可能是长图渲染或资源不足')),12000)})
        ]);
      }finally{clearTimeout(timer)}
      if(!image.data)throw Error(stage+'：浏览器未返回PNG数据');
      const file=output+'.tile-'+tiles.length+'.png';
      fs.writeFileSync(file,Buffer.from(image.data,'base64'));
      tiles.push({file,y,height:h});
      if(!options.clip)break;
    }
    fs.writeFileSync(output+'.tiles.json',JSON.stringify({width,height,tiles}));
    console.error('PNG分块已写入：'+tiles.length);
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

        def send_head(self):
            # Chromium needs byte ranges to seek accurately in long MP4s.
            self._byte_range=None
            value=self.headers.get('Range')
            path=Path(self.translate_path(self.path))
            if not value or not path.is_file():return super().send_head()
            import re
            match=re.fullmatch(r'bytes=(\d*)-(\d*)',value.strip())
            size=path.stat().st_size
            if match and any(match.groups()):
                left,right=match.groups()
                start=int(left) if left else max(0,size-int(right))
                end=min(size-1,int(right)) if right and left else size-1
                valid=size>0 and 0<=start<=end and start<size and (left or int(right)>0)
            else:valid=False
            if not valid:
                self.send_response(416);self.send_header('Content-Range',f'bytes */{size}');self.send_header('Content-Length','0');self.end_headers();return None
            stream=path.open('rb');stream.seek(start)
            self._byte_range=(start,end)
            self.send_response(206)
            self.send_header('Content-Type',self.guess_type(str(path)))
            self.send_header('Accept-Ranges','bytes')
            self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
            self.send_header('Content-Length',str(end-start+1))
            self.end_headers();return stream

        def copyfile(self,source,outputfile):
            try:
                bounds=getattr(self,'_byte_range',None)
                if bounds is None:return super().copyfile(source,outputfile)
                remaining=bounds[1]-bounds[0]+1
                while remaining:
                    chunk=source.read(min(1024*1024,remaining))
                    if not chunk:break
                    outputfile.write(chunk);remaining-=len(chunk)
            except (BrokenPipeError,ConnectionResetError):pass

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
        for attempt in range(2):
            try:
                return _capture_png(url, target, should_stop, ready=ready, prepare=prepare, full_page=full_page)
            except Exception as error:
                if attempt or should_stop() or not any(word in str(error) for word in ('未写出PNG', '提前退出')):
                    raise
        return False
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
                    worker_output = log.read().strip()
                    failure = next((line for line in reversed(worker_output.splitlines()) if line.startswith('失败阶段：')), '')
                    raise RuntimeError(failure or worker_output[-1000:] or '浏览器截图失败')
                if should_stop():
                    return False
                manifest = image_path.with_suffix(image_path.suffix+'.tiles.json')
                if manifest.is_file():
                    import json
                    layout = json.loads(manifest.read_text(encoding='utf-8'))
                    canvas = Image.new('RGB', (layout['width'], layout['height']))
                    for tile in layout['tiles']:
                        tile_path = Path(tile['file']).resolve()
                        if tile_path.parent != Path(folder).resolve():
                            raise RuntimeError('截图分块路径异常')
                        with Image.open(tile_path) as piece:
                            if piece.size != (layout['width'], tile['height']):
                                raise RuntimeError('截图分块尺寸异常')
                            canvas.paste(piece.convert('RGB'), (0, tile['y']))
                    canvas.save(image_path)
                    canvas.close()
                if not image_path.is_file():
                    raise RuntimeError('浏览器截图进程结束但未写出PNG文件（可能渲染资源不足或进程中断）')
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
                failure = next((line for line in reversed(detail.splitlines()) if line.startswith('失败阶段：')), '')
                reason = failure or str(exc)
                if failure and failure not in str(exc): reason = f'{type(exc).__name__}：{exc}；{failure}'
                raise RuntimeError(f"{reason}{hint}") from exc
            finally:
                for process in (worker, chrome):
                    if process is not None and process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()

# Deterministic page frames avoid OS screen sharing prompts and window capture.
_RECORD = _CAPTURE[:_CAPTURE.index('    const options = {format:')]+r'''
    const duration = Number(fullPage), fps = 12;
    if (!(duration > 0 && duration <= 180)) throw new Error('演示时长无效');
    const total = Math.ceil(duration * fps);
    for (let frame = 0; frame < total; frame++) {
      stage = '自动导览第 ' + frame + '/' + total + ' 帧';
      await evaluate('window.demoFrame(' + (frame / fps) + ')');
      const result = await call('Page.captureScreenshot', {format:'jpeg',quality:90,captureBeyondViewport:false});
      if (!process.stdout.write(Buffer.from(result.data,'base64'))) {
        await new Promise(resolve=>process.stdout.once('drain',resolve));
      }
      if (frame % fps === 0) console.error('DEMO_PROGRESS=' + Math.floor(frame/total*100));
    }
  } finally { socket.close(); }
}
capture().catch(error=>{ console.error('失败阶段：'+stage+'；'+error.message);process.exit(1); });
'''
_RECORD = _RECORD.replace('expression, returnByValue: true', 'expression, returnByValue: true, awaitPromise: true')
_RECORD = _RECORD.replace('width: 1472, height: 1050', 'width: 1280, height: 720')



def _runtime_log(path):
    # Node/Chromium/FFmpeg write UTF-8 bytes directly to these file descriptors.
    # Never let Windows choose GBK; tolerate a partial character while polling
    # a live writer and preserve diagnostics even for unexpected native bytes.
    return Path(path).open('w+', encoding='utf-8', errors='replace')


def record_page(url, target, duration, should_stop, progress=lambda value: None, *, audio_segments=()):
    """Render a source-backed automated tour as an MP4, atomically."""
    import math
    from .dedup.processor import probe, ProcessingCancelled
    from .media_tools import executable
    target = Path(target)
    # Upload proof has a separate 10 MB limit; main episode bitrate rules do not apply.
    proof_rate = min(2_000_000, int(9_000_000*8*.8/max(duration,1)))
    target.parent.mkdir(parents=True,exist_ok=True)
    while not _CAPTURE_LOCK.acquire(timeout=.2):
        if should_stop():
            raise ProcessingCancelled()
    chrome = worker = encoder = None
    try:
        if should_stop():
            raise ProcessingCancelled()
        browser, node = _browser(), _node_executable()
        with tempfile.TemporaryDirectory(prefix='.demo-',dir=target.parent,ignore_cleanup_errors=True) as folder:
            folder = Path(folder)
            profile = folder/'browser'
            pending = folder/'demo.mp4'
            with _runtime_log(folder/'browser.log') as browser_log, _runtime_log(folder/'worker.log') as worker_log, _runtime_log(folder/'encoder.log') as encoder_log:
                try:
                    chrome = external_popen([browser,'--headless=new','--disable-background-networking',
                        '--no-first-run','--no-default-browser-check','--disable-gpu','--log-level=2',
                        '--autoplay-policy=no-user-gesture-required','--remote-debugging-port=0',
                        f'--user-data-dir={profile}','about:blank'],env=_browser_environment(),
                        stdin=subprocess.DEVNULL,stdout=browser_log,stderr=browser_log,**hidden_process_options())
                    encoder = external_popen([executable('ffmpeg'),'-v','error','-nostdin','-y',
                        '-f','image2pipe','-framerate','12','-i','pipe:0','-an','-c:v','libx264',
                        '-preset','medium','-b:v',str(proof_rate),'-maxrate',str(proof_rate),
                        '-bufsize',str(proof_rate*2),'-pix_fmt','yuv420p','-movflags','+faststart',str(pending)],
                        stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=encoder_log,**hidden_process_options())
                    worker = external_popen([node,'-e',_RECORD,'--',str(profile/'DevToolsActivePort'),url,
                        '', 'window.demoReady === true', '', str(duration)],env=_browser_environment(),
                        stdin=subprocess.DEVNULL,stdout=encoder.stdin,stderr=worker_log,**hidden_process_options())
                    deadline = time.monotonic()+max(180,duration*12)
                    while worker.poll() is None:
                        if should_stop():
                            raise ProcessingCancelled()
                        if chrome.poll() is not None:
                            raise RuntimeError(f'演示录制浏览器退出，退出码 {chrome.returncode}')
                        if encoder.poll() is not None:
                            raise RuntimeError(f'演示视频编码器提前退出，退出码 {encoder.returncode}')
                        if time.monotonic()>deadline:
                            raise RuntimeError('工程演示录制超时')
                        worker_log.flush()
                        worker_log.seek(0)
                        lines = worker_log.read().splitlines()
                        values = [line.split('=',1)[1] for line in lines if line.startswith('DEMO_PROGRESS=')]
                        if values:
                            progress(int(values[-1]))
                        time.sleep(.25)
                    if worker.returncode:
                        raise RuntimeError('工作台自动导览失败')
                    encoder.stdin.close()
                    while encoder.poll() is None:
                        if should_stop():
                            raise ProcessingCancelled()
                        if time.monotonic()>deadline:
                            raise RuntimeError('工程演示编码超时')
                        time.sleep(.15)
                    if encoder.returncode:
                        raise RuntimeError('工程演示视频编码失败')
                    info = probe(pending)
                    expected = math.ceil(duration*12)/12
                    if (info['width'],info['height']) != (1280,720) or abs(info['duration']-expected)>.3:
                        raise RuntimeError(f'演示视频校验失败：预期 {expected:.2f} 秒，实际 {info}')
                    if audio_segments:
                        pending = _mix_demo_audio(pending,folder,audio_segments,duration,should_stop,encoder_log)
                    if should_stop():
                        raise ProcessingCancelled()
                    if pending.stat().st_size>10_000_000:
                        raise RuntimeError(f'制作证明视频超过上传限制：{pending.stat().st_size/1_000_000:.2f} MB（上限10 MB）')
                    pending.replace(target)
                    progress(100)
                except Exception as error:
                    if not isinstance(error,ProcessingCancelled):
                        details = []
                        for name,stream in [('browser',browser_log),('workbench',worker_log),('encoder',encoder_log)]:
                            stream.flush();stream.seek(0)
                            details.append(name+': '+stream.read()[-5000:])
                        diagnostic = target.with_suffix('.errors.log')
                        diagnostic.write_text(str(error)+'\n'+'\n'.join(details),encoding='utf-8')
                        detail = '\n'.join(details)[-3500:]
                        raise RuntimeError(f'{error} — {detail}；诊断：{diagnostic}') from error
                    raise
                finally:
                    for process in (worker,encoder,chrome):
                        if process and process.poll() is None:
                            process.terminate()
                            try:
                                process.wait(timeout=3)
                            except subprocess.TimeoutExpired:
                                process.kill();process.wait()
                    if encoder and encoder.stdin and not encoder.stdin.closed:
                        try:
                            encoder.stdin.close()
                        except OSError:
                            pass
    finally:
        _CAPTURE_LOCK.release()
    return target


def _mix_demo_audio(video,folder,segments,duration,should_stop,log):
    """Use the same short clips and tour clock as the rendered frames."""
    from .dedup.processor import probe, ProcessingCancelled
    from .media_tools import executable
    usable=[s for s in segments if probe(s['path']).get('has_audio')]
    if not usable:return video
    output=folder/'with-audio.mp4'
    command=[executable('ffmpeg'),'-v','error','-nostdin','-y','-i',str(video)]
    filters=[];labels=[]
    for index,segment in enumerate(usable,1):
        command+=['-i',str(segment['path'])]
        filters.append(f"[{index}:a]atrim=duration={segment['seconds']},asetpts=PTS-STARTPTS,aresample=48000,adelay={round(segment['start']*1000)}:all=1[a{index}]")
        labels.append(f'[a{index}]')
    filters.append(''.join(labels)+f"amix=inputs={len(labels)}:normalize=0,apad,atrim=duration={duration}[audio]")
    command+=['-filter_complex',';'.join(filters),'-map','0:v','-map','[audio]','-c:v','copy','-c:a','aac','-b:a','96k','-t',str(duration),'-movflags','+faststart',str(output)]
    process=external_popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=log,**hidden_process_options())
    deadline=time.monotonic()+120
    try:
        while process.poll() is None:
            if should_stop():raise ProcessingCancelled()
            if time.monotonic()>deadline:raise RuntimeError('工程演示片段音频合成120秒超时')
            time.sleep(.1)
        if process.returncode:raise RuntimeError(f'工程演示片段音频合成失败，退出码{process.returncode}')
        if not probe(output).get('has_audio'):raise RuntimeError('工程演示音轨校验失败')
        return output
    finally:
        if process.poll() is None:
            process.terminate()
            try:process.wait(timeout=3)
            except subprocess.TimeoutExpired:process.kill();process.wait()

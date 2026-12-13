"""Run the bundled FableCut editor as a local-only companion service."""
from __future__ import annotations
from .process_utils import managed_popen

import atexit
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from .media_tools import executable as media_executable
from .process_utils import hidden_process_options


def _resource_root() -> Path:
    if getattr(sys, "_MEIPASS", None):
        return Path(sys._MEIPASS) / "fablecut"
    return Path(__file__).resolve().parents[1] / "vendor" / "fablecut" / "editor"


def _node_environment() -> dict[str, str]:
    env = os.environ.copy()
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        # PyInstaller's library paths belong to Python, not the companion Node process.
        for key in ("DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH"):
            env.pop(key, None)
    return env


def _node_executable() -> str:
    name = "node.exe" if sys.platform == "win32" else "node"
    candidates = []
    if getattr(sys, "_MEIPASS", None):
        candidates.append(Path(sys._MEIPASS) / "fablecut-node" / name)
    candidates.append(Path(__file__).resolve().parents[1] / "vendor" / "fablecut" / "node" / name)
    if shutil.which("node"):
        candidates.append(Path(shutil.which("node")))
    if sys.platform == "darwin":
        candidates.extend(Path(directory) / "node" for directory in (
            "/opt/homebrew/opt/node@24/bin", "/usr/local/opt/node@24/bin",
            "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"))
    failures = []
    for candidate in dict.fromkeys(candidates):
        if not candidate.is_file():
            continue
        try:
            result = subprocess.run([str(candidate), "--version"], capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", timeout=3, check=True, env=_node_environment(),
                                    **hidden_process_options())
            if int(result.stdout.strip().lstrip("v").split(".")[0]) < 18:
                raise ValueError("需要 Node.js 18 或更高版本")
            return str(candidate)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            detail = getattr(exc, "stderr", None) or str(exc)
            failures.append(f"{candidate}: {detail.strip()[:700]}")
    detail = "\n".join(failures)
    raise RuntimeError("没有可用的 Node.js 18+ 运行时，请重新安装包含运行时的最新版软件。"
                       + (f"\n{detail}" if detail else ""))


def _user_data_root() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "视频助手" / "FableCut"


def _copy_if_missing(source: str, destination: str) -> str:
    if not Path(destination).exists():
        shutil.copy2(source, destination)
    return destination


def _install_editor(source: Path, destination: Path) -> None:
    version_file = source / "VERSION.json" if (source / "VERSION.json").is_file() else source.parent / "VERSION.json"
    try:
        version = version_file.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"FableCut 资源不完整：{exc}") from exc
    digest = hashlib.sha256(version).hexdigest()
    stamp = destination / ".fablecut-resource-version"
    try:
        current = stamp.read_text(encoding="ascii").strip()
    except OSError:
        current = ""
    if current == digest and (destination / "server.js").is_file():
        return

    destination.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        target = destination / item.name
        if item.is_dir():
            if item.name == "library":
                shutil.copytree(item, target, dirs_exist_ok=True, copy_function=_copy_if_missing)
            continue
        shutil.copy2(item, target)
    stamp.write_text(digest + "\n", encoding="ascii")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class FableCutService:
    def __init__(self, runtime: Path | None = None) -> None:
        self.runtime = runtime
        self.process: subprocess.Popen | None = None
        self.port: int | None = None
        self._log_handle = None
        self._closed = threading.Event()
        if runtime is None:
            atexit.register(self.shutdown)

    @property
    def url(self) -> str | None:
        return f"http://127.0.0.1:{self.port}/" if self.port else None

    def start(self, timeout: float = 12.0) -> str:
        if self._closed.is_set():
            raise RuntimeError("FableCut 服务正在关闭。")
        if self.process and self.process.poll() is None and self.url:
            return self.url

        source = _resource_root()
        if not (source / "server.js").is_file():
            raise RuntimeError(f"找不到 FableCut 编辑器资源：{source}")
        node = _node_executable()
        runtime = self.runtime or _user_data_root()
        _install_editor(source, runtime)
        self.port = _free_port()
        if self._closed.is_set():
            self.port = None
            raise RuntimeError("FableCut 服务正在关闭。")
        env = _node_environment()
        env.update({"PORT": str(self.port), "HOST": "127.0.0.1"})
        path_entries = [str(Path(node).parent)]
        try:
            path_entries.insert(0, str(Path(media_executable("ffmpeg")).parent))
        except FileNotFoundError:
            pass
        existing_path = env.get("PATH", "")
        env["PATH"] = os.pathsep.join(dict.fromkeys(path_entries + existing_path.split(os.pathsep)))
        log_path = runtime / "fablecut-server.log"
        self._log_handle = log_path.open("a", encoding="utf-8")
        try:
            process = managed_popen(
                [node, "server.js"], cwd=runtime, env=env,
                stdin=subprocess.DEVNULL, stdout=self._log_handle,
                stderr=subprocess.STDOUT, **hidden_process_options(),
            )
            self.process = process
        except OSError as exc:
            self._close_log()
            self.port = None
            raise RuntimeError(f"启动 FableCut 失败：{exc}") from exc

        deadline = time.monotonic() + timeout
        url = self.url
        while time.monotonic() < deadline:
            if self._closed.is_set():
                self.stop()
                raise RuntimeError("FableCut 启动已取消。")
            if process.poll() is not None:
                detail = self._read_log_tail(log_path)
                self.stop()
                raise RuntimeError("FableCut 服务意外退出。" + (f"\n{detail}" if detail else ""))
            try:
                with urllib.request.urlopen(url, timeout=0.4) as response:
                    if response.status == 200:
                        return url
            except OSError:
                time.sleep(0.15)
        detail = self._read_log_tail(log_path)
        self.stop()
        raise RuntimeError("等待 FableCut 启动超时。" + (f"\n{detail}" if detail else ""))

    def stop(self) -> None:
        process = self.process
        self.process = None
        self.port = None
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        self._close_log()

    def shutdown(self) -> None:
        self._closed.set()
        self.stop()

    def _close_log(self) -> None:
        if self._log_handle:
            self._log_handle.close()
            self._log_handle = None

    @staticmethod
    def _read_log_tail(path: Path) -> str:
        try:
            return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-12:])
        except OSError:
            return ""

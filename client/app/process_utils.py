"""Platform-specific options for non-interactive companion processes."""
import subprocess
import sys
import threading

_EXTERNAL_LAUNCH_LOCK = threading.RLock()


def _external_popen_raw(command, **options):
    """Do not pass PyInstaller's Windows DLL search override to Chromium/Node."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return subprocess.Popen(command, **options)
    import ctypes
    with _EXTERNAL_LAUNCH_LOCK:
        kernel = ctypes.windll.kernel32
        kernel.SetDllDirectoryW.argtypes = [ctypes.c_wchar_p]
        kernel.SetDllDirectoryW.restype = ctypes.c_int
        size = kernel.GetDllDirectoryW(0, None)
        previous = ctypes.create_unicode_buffer(size + 1)
        kernel.GetDllDirectoryW(len(previous), previous)
        if not kernel.SetDllDirectoryW(None):
            raise ctypes.WinError()
        try:
            return subprocess.Popen(command, **options)
        finally:
            kernel.SetDllDirectoryW(previous.value or None)


def hidden_process_options():
    """Suppress Windows console creation without changing pipes or lifecycle.

    Output capture, progress polling, cancellation and exit-code handling stay
    with each caller. Do not apply this to intentionally visible applications.
    """
    if sys.platform != "win32":
        return {}
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    return {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": startup}


def managed_popen(command, **options):
    """Run a companion under the Rust process-tree supervisor when available."""
    from .native_core import popen
    return popen(command, **options)


def external_popen(command, **options):
    return managed_popen(command, **options)


def managed_run(command, **options):
    from .native_core import run
    return run(command, **options)

"""Platform-specific options for non-interactive companion processes."""
import subprocess
import sys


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

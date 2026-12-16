"""Start the installed shortcut entry point on an isolated Windows CI desktop."""
import ctypes
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess
import sys
import time


def main(exe: Path) -> None:
    if os.name != "nt" or os.environ.get("CI") != "true":
        raise RuntimeError("Only run on an isolated Windows CI runner")
    exe = exe.resolve(strict=True)
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.FindWindowW.argtypes = (w.LPCWSTR, w.LPCWSTR)
    user.FindWindowW.restype = w.HWND
    user.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))
    user.GetWindowThreadProcessId.restype = w.DWORD
    user.SendMessageTimeoutW.argtypes = (
        w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    )
    user.SendMessageTimeoutW.restype = w.LPARAM
    user.PostMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    user.PostMessageW.restype = w.BOOL
    if not user.FindWindowW("Progman", None):
        raise RuntimeError("BLOCKED: no interactive Explorer desktop")
    if user.FindWindowW("AreaMarkerTrayWindow", "AreaMarker"):
        raise RuntimeError("Runner already has an AreaMarker tray process")
    with subprocess.Popen([str(exe), "--installed"], cwd=exe.parent) as process:
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"Installed tray exited early: {process.returncode}")
                hwnd = user.FindWindowW("AreaMarkerTrayWindow", "AreaMarker")
                if hwnd:
                    pid = w.DWORD()
                    if user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) and pid.value == process.pid:
                        break
                time.sleep(0.05)
            else:
                raise RuntimeError("Installed shortcut did not create its tray window")
            result = ctypes.c_size_t()
            if not user.SendMessageTimeoutW(hwnd, 0, 0, 0, 2, 3000, ctypes.byref(result)):
                raise RuntimeError("Installed tray message loop is not responding")
            if not user.PostMessageW(hwnd, 0x0010, 0, 0):  # WM_CLOSE
                raise ctypes.WinError(ctypes.get_last_error())
            if process.wait(timeout=8) != 0:
                raise RuntimeError(f"Installed tray failed to close: {process.returncode}")
            if user.FindWindowW("AreaMarkerTrayWindow", "AreaMarker"):
                raise RuntimeError("Tray window remained after the process closed")
            print("Installed shortcut entry: responsive native tray window and clean exit", flush=True)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=8)


if __name__ == "__main__":
    main(Path(sys.argv[1]))

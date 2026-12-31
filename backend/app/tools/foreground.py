"""Local Windows foreground preflight. This never injects input or changes focus."""

from __future__ import annotations

import asyncio
import ctypes
import sys
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import PureWindowsPath


@dataclass(frozen=True)
class Focus:
    window: int
    pid: int
    control: int
    app: str
    last_input: int


class GuiInfo(ctypes.Structure):
    _fields_ = [
        ("size", wt.DWORD),
        ("flags", wt.DWORD),
        ("active", wt.HWND),
        ("focus", wt.HWND),
        ("capture", wt.HWND),
        ("menu", wt.HWND),
        ("move", wt.HWND),
        ("caret", wt.HWND),
        ("rect", wt.RECT),
    ]


class LastInput(ctypes.Structure):
    _fields_ = [("size", wt.UINT), ("tick", wt.DWORD)]


def foreground() -> Focus | None:
    """Capture a process and focused control, never the contents of the user's screen."""
    if sys.platform != "win32":
        return None
    ui = ctypes.windll.user32
    kernel = ctypes.windll.kernel32
    info = GuiInfo(size=ctypes.sizeof(GuiInfo))
    last = LastInput(size=ctypes.sizeof(LastInput))
    if not (
        ui.GetGUIThreadInfo(0, ctypes.byref(info))
        and info.active
        and info.focus
        and ui.GetLastInputInfo(ctypes.byref(last))
    ):
        return None
    pid = wt.DWORD()
    ui.GetWindowThreadProcessId(wt.HWND(info.active), ctypes.byref(pid))
    kernel.OpenProcess.restype = wt.HANDLE
    process = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return None
    try:
        image = ctypes.create_unicode_buffer(32768)
        size = wt.DWORD(len(image))
        if not kernel.QueryFullProcessImageNameW(wt.HANDLE(process), 0, image, ctypes.byref(size)):
            return None
        return Focus(
            info.active, pid.value, info.focus, PureWindowsPath(image.value).stem.casefold(), last.tick
        )
    finally:
        kernel.CloseHandle(wt.HANDLE(process))


async def stable_target(app: str) -> Focus | None:
    name = app.strip().casefold().removesuffix(".exe")
    first = foreground()
    if not first or first.app != name:
        return None
    # A changed control in the same application is still a different target.
    await asyncio.sleep(0.25)
    return first if foreground() == first else None

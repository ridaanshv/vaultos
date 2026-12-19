from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
import sys
from typing import Any

_VIRTUAL_KEYWORDS = ("virtual", "idd", "parsec", "mttvdd", "spacedesk", "indirect")
_DPI_AWARE_DONE = False


def _ensure_dpi_aware() -> None:
    global _DPI_AWARE_DONE
    if _DPI_AWARE_DONE or sys.platform != "win32" or os.environ.get("PYTEST_CURRENT_TEST"):
        return
    _DPI_AWARE_DONE = True
    try:
        user32 = ctypes.windll.user32
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):  # PER_MONITOR_AWARE_V2
            return
    except Exception:
        pass
    try:
        shcore = ctypes.windll.shcore
        shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        shcore.SetProcessDpiAwareness.restype = ctypes.c_long
        if shcore.SetProcessDpiAwareness(2) == 0:
            return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


@dataclass(frozen=True)
class DisplayInfo:
    id: str
    name: str
    left: int
    top: int
    right: int
    bottom: int
    width: int
    height: int
    pixel_width: int
    pixel_height: int
    refresh_rate: int
    dpi: int
    primary: bool
    is_virtual: bool

    @property
    def bounds(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.right, self.bottom)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "left": self.left,
            "top": self.top,
            "right": self.right,
            "bottom": self.bottom,
            "width": self.width,
            "height": self.height,
            "pixel_width": self.pixel_width,
            "pixel_height": self.pixel_height,
            "refresh_rate": self.refresh_rate,
            "dpi": self.dpi,
            "primary": self.primary,
            "is_virtual": self.is_virtual,
        }


def _fallback_display() -> DisplayInfo:
    return DisplayInfo(
        id="DISPLAY1",
        name="Primary Display",
        left=0,
        top=0,
        right=1920,
        bottom=1080,
        width=1920,
        height=1080,
        pixel_width=1920,
        pixel_height=1080,
        refresh_rate=60,
        dpi=96,
        primary=True,
        is_virtual=False,
    )


def get_virtual_screen_bounds() -> tuple[int, int, int, int]:
    """Returns (origin_x, origin_y, width, height) of the Windows virtual desktop."""
    if sys.platform != "win32":
        return (0, 0, 1920, 1080)
    _ensure_dpi_aware()
    try:
        user32 = ctypes.windll.user32
        x = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
        y = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
        w = int(user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
        h = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
        if w > 0 and h > 0:
            return (x, y, w, h)
    except Exception:
        pass
    return (0, 0, 1920, 1080)


if sys.platform == "win32":
    class _MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
            ("szDevice", wintypes.WCHAR * 32),
        ]

    class _DEVMODEW(ctypes.Structure):
        _fields_ = [
            ("dmDeviceName", wintypes.WCHAR * 32),
            ("dmSpecVersion", wintypes.WORD),
            ("dmDriverVersion", wintypes.WORD),
            ("dmSize", wintypes.WORD),
            ("dmDriverExtra", wintypes.WORD),
            ("dmFields", wintypes.DWORD),
            ("dmPositionX", wintypes.LONG),
            ("dmPositionY", wintypes.LONG),
            ("dmDisplayOrientation", wintypes.DWORD),
            ("dmDisplayFixedOutput", wintypes.DWORD),
            ("dmColor", ctypes.c_short),
            ("dmDuplex", ctypes.c_short),
            ("dmYResolution", ctypes.c_short),
            ("dmTTOption", ctypes.c_short),
            ("dmCollate", ctypes.c_short),
            ("dmFormName", wintypes.WCHAR * 32),
            ("dmLogPixels", wintypes.WORD),
            ("dmBitsPerPel", wintypes.DWORD),
            ("dmPelsWidth", wintypes.DWORD),
            ("dmPelsHeight", wintypes.DWORD),
            ("dmDisplayFlags", wintypes.DWORD),
            ("dmDisplayFrequency", wintypes.DWORD),
            ("dmICMMethod", wintypes.DWORD),
            ("dmICMIntent", wintypes.DWORD),
            ("dmMediaType", wintypes.DWORD),
            ("dmDitherType", wintypes.DWORD),
            ("dmReserved1", wintypes.DWORD),
            ("dmReserved2", wintypes.DWORD),
            ("dmPanningWidth", wintypes.DWORD),
            ("dmPanningHeight", wintypes.DWORD),
        ]

    _MONITORENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )


def _normalize_display_id(device_name: str, index: int) -> str:
    clean = device_name.replace("\\\\.\\", "").strip()
    return clean if clean else f"DISPLAY{index}"


def enumerate_displays() -> list[DisplayInfo]:
    if sys.platform != "win32":
        return [_fallback_display()]
    _ensure_dpi_aware()

    displays: list[DisplayInfo] = []
    try:
        user32 = ctypes.windll.user32
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFOEXW)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), _MONITORENUMPROC, wintypes.LPARAM]
        user32.EnumDisplayMonitors.restype = wintypes.BOOL
        user32.EnumDisplaySettingsW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(_DEVMODEW)]
        user32.EnumDisplaySettingsW.restype = wintypes.BOOL
        try:
            shcore = ctypes.windll.shcore
            shcore.GetDpiForMonitor.argtypes = [wintypes.HMONITOR, ctypes.c_int, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
            shcore.GetDpiForMonitor.restype = ctypes.c_long
        except Exception:
            shcore = None

        ENUM_CURRENT_SETTINGS = 0xFFFFFFFF

        def _callback(hmonitor, _hdc, _lprect, _lparam):
            mi = _MONITORINFOEXW()
            mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
            if not user32.GetMonitorInfoW(hmonitor, ctypes.byref(mi)):
                return True

            dev_name = str(mi.szDevice or "")
            idx = len(displays) + 1
            disp_id = _normalize_display_id(dev_name, idx)
            rect = mi.rcMonitor
            px_w = max(1, int(rect.right - rect.left))
            px_h = max(1, int(rect.bottom - rect.top))
            refresh = 60

            dm = _DEVMODEW()
            dm.dmSize = ctypes.sizeof(_DEVMODEW)
            if dev_name and user32.EnumDisplaySettingsW(dev_name, ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
                if dm.dmPelsWidth > 0 and dm.dmPelsHeight > 0:
                    px_w = int(dm.dmPelsWidth)
                    px_h = int(dm.dmPelsHeight)
                if dm.dmDisplayFrequency > 1:
                    refresh = int(dm.dmDisplayFrequency)

            dpi = 96
            if shcore is not None:
                try:
                    dx = ctypes.c_uint(96)
                    dy = ctypes.c_uint(96)
                    if shcore.GetDpiForMonitor(hmonitor, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0 and dx.value >= 72:
                        dpi = int(dx.value)
                except Exception:
                    dpi = 96

            logical_w = max(1, round(px_w * 96 / dpi))
            logical_h = max(1, round(px_h * 96 / dpi))
            primary = bool(mi.dwFlags & 0x1)  # MONITORINFOF_PRIMARY
            low = dev_name.lower()
            is_virtual = any(k in low for k in _VIRTUAL_KEYWORDS)
            label = f"Display {idx} ({disp_id})" + (" [Primary]" if primary else "")

            displays.append(
                DisplayInfo(
                    id=disp_id,
                    name=label,
                    left=int(rect.left),
                    top=int(rect.top),
                    right=int(rect.right),
                    bottom=int(rect.bottom),
                    width=logical_w,
                    height=logical_h,
                    pixel_width=px_w,
                    pixel_height=px_h,
                    refresh_rate=refresh,
                    dpi=dpi,
                    primary=primary,
                    is_virtual=is_virtual,
                )
            )
            return True

        cb = _MONITORENUMPROC(_callback)
        user32.EnumDisplayMonitors(None, None, cb, 0)
    except Exception:
        displays = []

    if not displays:
        return [_fallback_display()]

    displays.sort(key=lambda d: (not d.primary, d.id))
    return displays


def list_display_modes(display_id: str) -> list[dict[str, int]]:
    fallback = [
        {"width": 3840, "height": 2160, "refresh_rate": 60},
        {"width": 2560, "height": 1440, "refresh_rate": 60},
        {"width": 1920, "height": 1080, "refresh_rate": 60},
        {"width": 1600, "height": 900, "refresh_rate": 60},
        {"width": 1280, "height": 720, "refresh_rate": 60},
    ]
    if sys.platform != "win32":
        return fallback

    device_name = display_id if display_id.startswith("\\\\.\\") else f"\\\\.\\{display_id}"
    seen: set[tuple[int, int, int]] = set()
    modes: list[dict[str, int]] = []
    try:
        user32 = ctypes.windll.user32
        dm = _DEVMODEW()
        dm.dmSize = ctypes.sizeof(_DEVMODEW)
        mode_idx = 0
        while mode_idx < 512 and user32.EnumDisplaySettingsW(device_name, mode_idx, ctypes.byref(dm)):
            mode_idx += 1
            w = int(dm.dmPelsWidth)
            h = int(dm.dmPelsHeight)
            hz = int(dm.dmDisplayFrequency or 60)
            if w < 640 or h < 480:
                continue
            key = (w, h, hz)
            if key not in seen:
                seen.add(key)
                modes.append({"width": w, "height": h, "refresh_rate": hz})
    except Exception:
        return fallback

    if not modes:
        return fallback

    modes.sort(key=lambda m: (m["width"] * m["height"], m["refresh_rate"]), reverse=True)
    return modes[:40]

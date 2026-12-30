from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import io
import os
import struct
import sys
import time

from PIL import Image, ImageDraw

from modules.vaultdesk.displays import DisplayInfo

FRAME_MAGIC = b"VD"
FRAME_VERSION = 0x01
FRAME_HEADER_FMT = "<2sBHHII"
FRAME_HEADER_SIZE = struct.calcsize(FRAME_HEADER_FMT)  # 15 bytes


def pack_frame_packet(width: int, height: int, seq: int, encode_ms: int, jpeg_bytes: bytes) -> bytes:
    """15-byte little-endian VaultDesk v1 header: magic('VD'), version(u8=1), width(u16), height(u16), seq(u32), encode_ms(u32) + JPEG."""
    return struct.pack(
        FRAME_HEADER_FMT,
        FRAME_MAGIC,
        FRAME_VERSION,
        max(1, min(65535, int(width))),
        max(1, min(65535, int(height))),
        int(seq) & 0xFFFFFFFF,
        max(0, min(0xFFFFFFFF, int(encode_ms))),
    ) + jpeg_bytes


if sys.platform == "win32":
    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class _BITMAPINFO(ctypes.Structure):
        _fields_ = [
            ("bmiHeader", _BITMAPINFOHEADER),
            ("bmiColors", wintypes.DWORD * 3),
        ]

    class _CURSORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("hCursor", wintypes.HANDLE),
            ("ptScreenPos", wintypes.POINT),
        ]

    class _ICONINFO(ctypes.Structure):
        _fields_ = [
            ("fIcon", wintypes.BOOL),
            ("xHotspot", wintypes.DWORD),
            ("yHotspot", wintypes.DWORD),
            ("hbmMask", wintypes.HBITMAP),
            ("hbmColor", wintypes.HBITMAP),
        ]


def _capture_win32_gdi(display: DisplayInfo, show_cursor: bool) -> Image.Image | None:
    if sys.platform != "win32" or os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    w = max(2, int(display.right - display.left))
    h = max(2, int(display.bottom - display.top))
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.GetCursorInfo.argtypes = [ctypes.POINTER(_CURSORINFO)]
    user32.GetCursorInfo.restype = wintypes.BOOL
    user32.GetIconInfo.argtypes = [wintypes.HICON, ctypes.POINTER(_ICONINFO)]
    user32.GetIconInfo.restype = wintypes.BOOL
    user32.DrawIconEx.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HICON,
        ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.HBRUSH, wintypes.UINT,
    ]
    user32.DrawIconEx.restype = wintypes.BOOL
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.BitBlt.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.GetDIBits.argtypes = [
        wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
        ctypes.c_void_p, ctypes.POINTER(_BITMAPINFO), wintypes.UINT,
    ]
    gdi32.GetDIBits.restype = ctypes.c_int
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL

    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return None
    hdc_mem = None
    hbitmap = None
    old_obj = None
    try:
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        if not hdc_mem:
            return None
        hbitmap = gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
        if not hbitmap:
            return None
        old_obj = gdi32.SelectObject(hdc_mem, hbitmap)
        SRCCOPY = 0x00CC0020
        CAPTUREBLT = 0x40000000
        ok = gdi32.BitBlt(hdc_mem, 0, 0, w, h, hdc_screen, int(display.left), int(display.top), SRCCOPY | CAPTUREBLT)
        if not ok:
            return None

        if show_cursor:
            try:
                ci = _CURSORINFO()
                ci.cbSize = ctypes.sizeof(_CURSORINFO)
                if user32.GetCursorInfo(ctypes.byref(ci)) and (ci.flags & 0x1) and ci.hCursor:
                    cx = ci.ptScreenPos.x - int(display.left)
                    cy = ci.ptScreenPos.y - int(display.top)
                    if 0 <= cx < w and 0 <= cy < h:
                        ii = _ICONINFO()
                        hx, hy = 0, 0
                        if user32.GetIconInfo(ci.hCursor, ctypes.byref(ii)):
                            hx, hy = int(ii.xHotspot), int(ii.yHotspot)
                            if ii.hbmMask:
                                gdi32.DeleteObject(ii.hbmMask)
                            if ii.hbmColor:
                                gdi32.DeleteObject(ii.hbmColor)
                        DI_NORMAL = 0x0003
                        user32.DrawIconEx(hdc_mem, cx - hx, cy - hy, ci.hCursor, 0, 0, 0, None, DI_NORMAL)
            except Exception:
                pass

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0

        buf = ctypes.create_string_buffer(w * h * 4)
        lines = gdi32.GetDIBits(hdc_mem, hbitmap, 0, h, buf, ctypes.byref(bmi), 0)
        if lines != h:
            return None

        return Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1).copy()
    except Exception:
        return None
    finally:
        if hdc_mem and old_obj:
            gdi32.SelectObject(hdc_mem, old_obj)
        if hbitmap:
            gdi32.DeleteObject(hbitmap)
        if hdc_mem:
            gdi32.DeleteDC(hdc_mem)
        if hdc_screen:
            user32.ReleaseDC(0, hdc_screen)


def _render_fallback_frame(display: DisplayInfo, max_w: int, max_h: int) -> Image.Image:
    w = min(max_w, max(640, display.pixel_width))
    h = min(max_h, max(360, display.pixel_height))
    w = max(2, (w // 2) * 2)
    h = max(2, (h // 2) * 2)
    img = Image.new("RGB", (w, h), (22, 24, 28))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, w - 20, h - 20], outline=(224, 114, 74), width=2)
    draw.text((40, 44), f"VaultOS VaultDesk | {display.name}", fill=(241, 239, 234))
    draw.text((40, 74), f"{display.pixel_width}x{display.pixel_height} @{display.refresh_rate}Hz", fill=(166, 173, 184))
    draw.text((40, 104), time.strftime("Frame %H:%M:%S"), fill=(166, 173, 184))
    return img


def capture_display_jpeg(
    display: DisplayInfo,
    max_width: int = 1920,
    max_height: int = 1080,
    quality: int = 78,
    show_cursor: bool = True,
) -> tuple[bytes, int, int, str, float]:
    """Captures target display as JPEG. Returns (jpeg_bytes, width, height, digest, encode_ms)."""
    started = time.perf_counter()
    img = _capture_win32_gdi(display, show_cursor=show_cursor)
    if img is None:
        img = _render_fallback_frame(display, max_width, max_height)

    iw, ih = img.size
    scale = min(1.0, max_width / max(1, iw), max_height / max(1, ih))
    if scale < 0.999:
        nw = max(2, (int(iw * scale) // 2) * 2)
        nh = max(2, (int(ih * scale) // 2) * 2)
        img = img.resize((nw, nh), Image.Resampling.BILINEAR)
        iw, ih = nw, nh

    raw_bytes = img.tobytes()
    digest = hashlib.blake2b(raw_bytes[::96], digest_size=8).hexdigest()

    out = io.BytesIO()
    img.save(out, format="JPEG", quality=max(25, min(95, int(quality))), optimize=False, subsampling="4:2:0")
    jpeg_bytes = out.getvalue()
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return jpeg_bytes, iw, ih, digest, elapsed_ms

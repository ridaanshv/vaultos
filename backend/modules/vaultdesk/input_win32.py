from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import math
import struct
import sys
import threading
from typing import Any, Callable

from modules.vaultdesk.displays import get_virtual_screen_bounds

# VaultDesk v1 binary input wire protocol (version byte 0x01, opcodes 0x10..0x15, little-endian).
VD_PROTO_VERSION = 0x01
VD_OP_POINTER_MOVE = 0x10
VD_OP_POINTER_DOWN = 0x11
VD_OP_POINTER_UP = 0x12
VD_OP_SCROLL = 0x13
VD_OP_KEY_DOWN = 0x14
VD_OP_KEY_UP = 0x15

# Virtual-key fallback slots for keys without a direct Set-1 scan code
_PAUSE_SLOT = 0x45
_HANGUL_SLOT = 0x7F
_HANJA_SLOT = 0xFF

# Win32 SendInput constants
_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1

_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_XDOWN = 0x0080
_MOUSEEVENTF_XUP = 0x0100
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_HWHEEL = 0x1000
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_MOUSEEVENTF_ABSOLUTE = 0x8000

_XBUTTON1 = 0x0001
_XBUTTON2 = 0x0002

_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_KEYEVENTF_SCANCODE = 0x0008

_VK_PAUSE = 0x13
_VK_HANGUL = 0x15
_VK_HANJA = 0x19

_MOUSE_BUTTON_COUNT = 5
_DOWN_FLAGS = (
    _MOUSEEVENTF_LEFTDOWN,
    _MOUSEEVENTF_MIDDLEDOWN,
    _MOUSEEVENTF_RIGHTDOWN,
    _MOUSEEVENTF_XDOWN,
    _MOUSEEVENTF_XDOWN,
)
_UP_FLAGS = (
    _MOUSEEVENTF_LEFTUP,
    _MOUSEEVENTF_MIDDLEUP,
    _MOUSEEVENTF_RIGHTUP,
    _MOUSEEVENTF_XUP,
    _MOUSEEVENTF_XUP,
)
_BUTTON_DATA = (0, 0, 0, _XBUTTON1, _XBUTTON2)

_LETTER_SCANS = (
    0x1E, 0x30, 0x2E, 0x20, 0x12, 0x21, 0x22, 0x23, 0x17, 0x24, 0x25, 0x26, 0x32,
    0x31, 0x18, 0x19, 0x10, 0x13, 0x1F, 0x14, 0x16, 0x2F, 0x11, 0x2D, 0x15, 0x2C,
)
_NUMPAD_DIGIT_SCANS = (0x52, 0x4F, 0x50, 0x51, 0x4B, 0x4C, 0x4D, 0x47, 0x48, 0x49)
_FUNC_SCANS = (
    0x3B, 0x3C, 0x3D, 0x3E, 0x3F, 0x40, 0x41, 0x42, 0x43, 0x44, 0x57, 0x58,
    0x64, 0x65, 0x66, 0x67, 0x68, 0x69, 0x6A, 0x6B, 0x6C, 0x6D, 0x6E, 0x76,
)

_NAMED_SCANS: dict[str, int] = {
    "Escape": 0x01,
    "Minus": 0x0C,
    "Equal": 0x0D,
    "Backspace": 0x0E,
    "Tab": 0x0F,
    "BracketLeft": 0x1A,
    "BracketRight": 0x1B,
    "Enter": 0x1C,
    "ControlLeft": 0x1D,
    "Semicolon": 0x27,
    "Quote": 0x28,
    "Backquote": 0x29,
    "ShiftLeft": 0x2A,
    "Backslash": 0x2B,
    "IntlHash": 0x2B,
    "Comma": 0x33,
    "Period": 0x34,
    "Slash": 0x35,
    "ShiftRight": 0x36,
    "NumpadMultiply": 0x37,
    "AltLeft": 0x38,
    "Space": 0x39,
    "CapsLock": 0x3A,
    "Pause": _PAUSE_SLOT,
    "ScrollLock": 0x46,
    "NumpadSubtract": 0x4A,
    "NumpadAdd": 0x4E,
    "NumpadDecimal": 0x53,
    "IntlBackslash": 0x56,
    "NumpadEqual": 0x59,
    "KanaMode": 0x70,
    "IntlRo": 0x73,
    "Convert": 0x79,
    "NonConvert": 0x7B,
    "IntlYen": 0x7D,
    "NumpadComma": 0x7E,
    "Lang1": _HANGUL_SLOT,
    "Lang2": _HANJA_SLOT,
    "MediaTrackPrevious": 0x90,
    "MediaTrackNext": 0x99,
    "NumpadEnter": 0x9C,
    "ControlRight": 0x9D,
    "AudioVolumeMute": 0xA0,
    "MediaPlayPause": 0xA2,
    "MediaStop": 0xA4,
    "AudioVolumeDown": 0xAE,
    "AudioVolumeUp": 0xB0,
    "NumpadDivide": 0xB5,
    "PrintScreen": 0xB7,
    "AltRight": 0xB8,
    "NumLock": 0xC5,
    "Home": 0xC7,
    "ArrowUp": 0xC8,
    "PageUp": 0xC9,
    "ArrowLeft": 0xCB,
    "ArrowRight": 0xCD,
    "End": 0xCF,
    "ArrowDown": 0xD0,
    "PageDown": 0xD1,
    "Insert": 0xD2,
    "Delete": 0xD3,
    "MetaLeft": 0xDB,
    "MetaRight": 0xDC,
    "ContextMenu": 0xDD,
}


def scan_code_for_dom(code: str) -> int:
    """Encodes a W3C KeyboardEvent.code into IBM PC AT Set-1 scan code (bit 7 = E0 extended)."""
    if len(code) == 4 and code.startswith("Key") and "A" <= code[3] <= "Z":
        return _LETTER_SCANS[ord(code[3]) - ord("A")]
    if len(code) == 6 and code.startswith("Digit") and "0" <= code[5] <= "9":
        return 0x0B if code[5] == "0" else 0x02 + (ord(code[5]) - ord("1"))
    if len(code) == 7 and code.startswith("Numpad") and "0" <= code[6] <= "9":
        return _NUMPAD_DIGIT_SCANS[ord(code[6]) - ord("0")]
    if 2 <= len(code) <= 3 and code[0] == "F" and code[1:].isdigit():
        n = int(code[1:])
        if 1 <= n <= 24:
            return _FUNC_SCANS[n - 1]
    return _NAMED_SCANS.get(code, 0)


if sys.platform == "win32":
    _ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("mi", _MOUSEINPUT),
            ("ki", _KEYBDINPUT),
            ("hi", _HARDWAREINPUT),
        ]

    class _INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [
            ("type", wintypes.DWORD),
            ("u", _INPUT_UNION),
        ]

    _USER32_SENDINPUT = ctypes.windll.user32.SendInput
    _USER32_SENDINPUT.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
    _USER32_SENDINPUT.restype = wintypes.UINT


def _seq_is_newer(seq: int, last_seq: int) -> bool:
    """Signed 32-bit wraparound comparison to drop stale out-of-order packets."""
    diff = (seq - last_seq) & 0xFFFFFFFF
    return 0 < diff < 0x80000000


class DeskInputController:
    """Win32 SendInput controller for VaultDesk v1 binary input and Unicode text."""

    def __init__(
        self,
        bounds: tuple[int, int, int, int],
        enabled: bool = True,
        event_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._bounds = bounds
        self.enabled = enabled
        self._sink = event_sink
        self._lock = threading.Lock()
        self._held_keys: set[int] = set()
        self._held_buttons: set[int] = set()
        self._has_pointer_seq = False
        self._last_pointer_seq = 0

    def update_bounds(self, bounds: tuple[int, int, int, int]) -> None:
        with self._lock:
            self._bounds = bounds

    def _norm_to_virtual(self, x_norm: float, y_norm: float) -> tuple[int, int]:
        left, top, right, bottom = self._bounds
        vx, vy, vw, vh = get_virtual_screen_bounds()
        cx = max(0.0, min(1.0, x_norm))
        cy = max(0.0, min(1.0, y_norm))
        px = left + cx * max(0, right - left - 1)
        py = top + cy * max(0, bottom - top - 1)
        ax = int(max(0.0, min(65535.0, (px - vx) * 65535.0 / max(1, vw - 1))))
        ay = int(max(0.0, min(65535.0, (py - vy) * 65535.0 / max(1, vh - 1))))
        return ax, ay

    def _emit_mouse(self, flags: int, x: int = 0, y: int = 0, data: int = 0) -> None:
        if not self.enabled:
            return
        if self._sink is not None:
            self._sink({"kind": "mouse", "flags": flags, "x": x, "y": y, "data": data})
            return
        if sys.platform != "win32":
            return
        inp = _INPUT()
        inp.type = _INPUT_MOUSE
        inp.mi = _MOUSEINPUT(x, y, data & 0xFFFFFFFF, flags, 0, 0)
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))

    def _emit_key_scan(self, encoded: int, up: bool) -> None:
        if not self.enabled:
            return
        if encoded in (_PAUSE_SLOT, _HANGUL_SLOT, _HANJA_SLOT):
            vk = _VK_PAUSE if encoded == _PAUSE_SLOT else (_VK_HANGUL if encoded == _HANGUL_SLOT else _VK_HANJA)
            flags = _KEYEVENTF_KEYUP if up else 0
            if self._sink is not None:
                self._sink({"kind": "key", "vk": vk, "scan": 0, "flags": flags, "up": up})
                return
            if sys.platform != "win32":
                return
            inp = _INPUT()
            inp.type = _INPUT_KEYBOARD
            inp.ki = _KEYBDINPUT(vk, 0, flags, 0, 0)
            ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
            return

        scan = encoded & 0x7F
        flags = _KEYEVENTF_SCANCODE
        if encoded & 0x80:
            flags |= _KEYEVENTF_EXTENDEDKEY
        if up:
            flags |= _KEYEVENTF_KEYUP
        if self._sink is not None:
            self._sink({"kind": "key", "vk": 0, "scan": scan, "flags": flags, "up": up})
            return
        if sys.platform != "win32":
            return
        inp = _INPUT()
        inp.type = _INPUT_KEYBOARD
        inp.ki = _KEYBDINPUT(0, scan, flags, 0, 0)
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))

    def _emit_unicode_text(self, text: str) -> None:
        if not self.enabled or not text:
            return
        if self._sink is not None:
            self._sink({"kind": "text", "text": text})
            return
        if sys.platform != "win32":
            return
        user32 = ctypes.windll.user32
        for ch in text:
            code_units = ch.encode("utf-16-le")
            for i in range(0, len(code_units), 2):
                unit = int.from_bytes(code_units[i : i + 2], "little")
                pair = (_INPUT * 2)()
                pair[0].type = _INPUT_KEYBOARD
                pair[0].ki = _KEYBDINPUT(0, unit, _KEYEVENTF_UNICODE, 0, 0)
                pair[1].type = _INPUT_KEYBOARD
                pair[1].ki = _KEYBDINPUT(0, unit, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP, 0, 0)
                user32.SendInput(2, pair, ctypes.sizeof(_INPUT))

    def _handle_button(self, button: int, down: bool) -> None:
        if not (0 <= button < _MOUSE_BUTTON_COUNT):
            return
        if down and button not in self._held_buttons:
            self._held_buttons.add(button)
            self._emit_mouse(_DOWN_FLAGS[button], 0, 0, _BUTTON_DATA[button])
        elif not down and button in self._held_buttons:
            self._held_buttons.discard(button)
            self._emit_mouse(_UP_FLAGS[button], 0, 0, _BUTTON_DATA[button])

    def _handle_key(self, code: str, down: bool) -> bool:
        encoded = scan_code_for_dom(code)
        if not encoded:
            return False
        if down:
            self._emit_key_scan(encoded, up=False)
            self._held_keys.add(encoded)
            return True
        if encoded in self._held_keys:
            self._held_keys.discard(encoded)
            self._emit_key_scan(encoded, up=True)
            return True
        return False

    def receive_binary(self, data: bytes) -> bool:
        if len(data) < 2 or data[0] != VD_PROTO_VERSION:
            return False
        op = data[1]
        with self._lock:
            if op == VD_OP_POINTER_MOVE:
                if len(data) != 11:
                    return False
                _ver, _op, _mods, x_raw, y_raw, seq = struct.unpack("<BBBHHI", data)
                if seq != 0:
                    if self._has_pointer_seq and not _seq_is_newer(seq, self._last_pointer_seq):
                        return False
                    self._last_pointer_seq = seq
                    self._has_pointer_seq = True
                ax, ay = self._norm_to_virtual(x_raw / 65535.0, y_raw / 65535.0)
                self._emit_mouse(_MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK, ax, ay, 0)
                return True

            if op in (VD_OP_POINTER_DOWN, VD_OP_POINTER_UP):
                if len(data) != 12:
                    return False
                _ver, _op, _mods, button, x_raw, y_raw, seq = struct.unpack("<BBBBHHI", data)
                if button >= _MOUSE_BUTTON_COUNT:
                    return False
                if seq != 0 and (not self._has_pointer_seq or _seq_is_newer(seq, self._last_pointer_seq)):
                    self._last_pointer_seq = seq
                    self._has_pointer_seq = True
                ax, ay = self._norm_to_virtual(x_raw / 65535.0, y_raw / 65535.0)
                self._emit_mouse(_MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK, ax, ay, 0)
                self._handle_button(button, down=(op == VD_OP_POINTER_DOWN))
                return True

            if op == VD_OP_SCROLL:
                if len(data) != 16:
                    return False
                _ver, _op, _mods, flags, x_raw, y_raw, dx_raw, dy_raw = struct.unpack("<BBBBHHff", data)
                if not math.isfinite(dx_raw) or not math.isfinite(dy_raw):
                    return False
                if flags & 0x02:
                    ax, ay = self._norm_to_virtual(x_raw / 65535.0, y_raw / 65535.0)
                    self._emit_mouse(_MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK, ax, ay, 0)
                dy = int(max(-2000.0, min(2000.0, -dy_raw)))
                dx = int(max(-2000.0, min(2000.0, dx_raw)))
                if dy:
                    self._emit_mouse(_MOUSEEVENTF_WHEEL, 0, 0, dy)
                if dx:
                    self._emit_mouse(_MOUSEEVENTF_HWHEEL, 0, 0, dx)
                return True

            if op in (VD_OP_KEY_DOWN, VD_OP_KEY_UP):
                if len(data) < 5:
                    return False
                code_len = data[4]
                if code_len == 0 or len(data) != 5 + code_len:
                    return False
                try:
                    code = data[5:].decode("utf-8")
                except UnicodeDecodeError:
                    return False
                return self._handle_key(code, down=(op == VD_OP_KEY_DOWN))

        return False

    def receive_json(self, raw: str) -> bool:
        if len(raw) > 8192:
            return False
        try:
            payload = json.loads(raw)
        except Exception:
            return False
        if not isinstance(payload, dict):
            return False

        msg_type = str(payload.get("type") or "")
        action = str(payload.get("action") or "")

        with self._lock:
            if msg_type == "key":
                if action in ("down", "up"):
                    return self._handle_key(str(payload.get("code") or ""), down=(action == "down"))
                return False

            if msg_type == "text":
                text = str(payload.get("text") or "")
                if not text:
                    return False
                self._emit_unicode_text(text[:2000])
                return True

            if msg_type in ("pointer", "wheel"):
                xv = payload.get("x")
                yv = payload.get("y")
                if not isinstance(xv, (int, float)) or not isinstance(yv, (int, float)):
                    return False
                if not math.isfinite(float(xv)) or not math.isfinite(float(yv)):
                    return False

                button = 0
                if msg_type == "pointer":
                    if action in ("down", "up"):
                        raw_btn = payload.get("button", 0)
                        if not isinstance(raw_btn, int) or not (0 <= raw_btn < _MOUSE_BUTTON_COUNT):
                            return False
                        button = raw_btn
                    raw_seq = payload.get("seq", 0)
                    seq = int(raw_seq) & 0xFFFFFFFF if isinstance(raw_seq, int) and raw_seq > 0 else 0
                    if seq != 0:
                        if action == "move" and self._has_pointer_seq and not _seq_is_newer(seq, self._last_pointer_seq):
                            return False
                        if not self._has_pointer_seq or _seq_is_newer(seq, self._last_pointer_seq):
                            self._last_pointer_seq = seq
                            self._has_pointer_seq = True

                ax, ay = self._norm_to_virtual(float(xv), float(yv))
                self._emit_mouse(_MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK, ax, ay, 0)

                if msg_type == "wheel":
                    dx_f = float(payload.get("dx", 0.0) or 0.0)
                    dy_f = float(payload.get("dy", 0.0) or 0.0)
                    if not math.isfinite(dx_f) or not math.isfinite(dy_f):
                        return False
                    dy = int(max(-2000.0, min(2000.0, -dy_f)))
                    dx = int(max(-2000.0, min(2000.0, dx_f)))
                    if dy:
                        self._emit_mouse(_MOUSEEVENTF_WHEEL, 0, 0, dy)
                    if dx:
                        self._emit_mouse(_MOUSEEVENTF_HWHEEL, 0, 0, dx)
                    return True

                if action in ("down", "up"):
                    self._handle_button(button, down=(action == "down"))
                return True

        return False

    def release_all(self) -> int:
        released = 0
        with self._lock:
            for encoded in sorted(self._held_keys):
                self._emit_key_scan(encoded, up=True)
                released += 1
            self._held_keys.clear()
            for btn in sorted(self._held_buttons):
                self._emit_mouse(_UP_FLAGS[btn], 0, 0, _BUTTON_DATA[btn])
                released += 1
            self._held_buttons.clear()
        return released

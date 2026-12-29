# Adapted from PyDirectInput (https://github.com/learncodebygaming/pydirectinput),
# Copyright (c) 2020 Ben Johnson, MIT License, which includes code derived from
# PyAutoGUI, Copyright (c) 2014 Al Sweigart, BSD 3-Clause License.
# Modified by Lumine 2 contributors. The upstream license text is reproduced below.
#
# MIT License
#
# Copyright (c) 2020 Ben Johnson
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#
# PyAutoGUI is Copyright (c) 2014, Al Sweigart
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
# * Redistributions of source code must retain the above copyright notice, this
#   list of conditions and the following disclaimer.
#
# * Redistributions in binary form must reproduce the above copyright notice,
#   this list of conditions and the following disclaimer in the documentation
#   and/or other materials provided with the distribution.
#
# * Neither the name of the PyAutoGUI nor the names of its
#   contributors may be used to endorse or promote products derived from
#   this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
# DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
# FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
# DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
# SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
# CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
# OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
# OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
"""Windows scan-code keyboard and relative mouse input, adapted from PyDirectInput."""

import ctypes
from ctypes import wintypes
import sys
import time

user32 = ctypes.windll.user32


def _enable_dpi_awareness():
    """Use physical screen pixels for window geometry, cursor and capture frames.

    Without this the process is DPI-virtualized: GetClientRect/ClientToScreen
    return logical pixels while DWM and Windows Graphics Capture report physical
    pixels, which breaks client-area cropping and cursor confinement on scaled
    displays.
    """
    try:
        set_context = getattr(user32, "SetProcessDpiAwarenessContext", None)
        if set_context is not None:
            set_context.argtypes = [ctypes.c_void_p]
            set_context.restype = wintypes.BOOL
            if set_context(ctypes.c_void_p(-4)):  # PER_MONITOR_AWARE_V2
                return
        try:
            if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:  # PER_MONITOR_DPI_AWARE
                return
        except Exception:
            pass
        user32.SetProcessDPIAware()
    except Exception:
        pass


if sys.platform == "win32":
    _enable_dpi_awareness()

SendInput = user32.SendInput
MapVirtualKey = user32.MapVirtualKeyW
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetClientRect.restype = wintypes.BOOL
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ClientToScreen.restype = wintypes.BOOL
user32.ClipCursor.argtypes = [ctypes.POINTER(wintypes.RECT)]
user32.ClipCursor.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
try:
    _dwmapi = ctypes.windll.dwmapi
    _dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                               ctypes.c_void_p, wintypes.DWORD]
    _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
except OSError:
    _dwmapi = None
MAPVK_VK_TO_VSC = 0
EXTENDED_KEY_OFFSET = 1024
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120
MOUSE_BUTTON_FLAGS = {"left": (0x0002, 0x0004), "middle": (0x0020, 0x0040), "right": (0x0008, 0x0010)}

# Keyboard Scan Code Mappings
KEYBOARD_MAPPING = {
    'escape': 0x01,
    'esc': 0x01,
    'f1': 0x3B,
    'f2': 0x3C,
    'f3': 0x3D,
    'f4': 0x3E,
    'f5': 0x3F,
    'f6': 0x40,
    'f7': 0x41,
    'f8': 0x42,
    'f9': 0x43,
    'f10': 0x44,
    'f11': 0x57,
    'f12': 0x58,
    'printscreen': 0x37 + EXTENDED_KEY_OFFSET,
    'prntscrn': 0x37 + EXTENDED_KEY_OFFSET,
    'prtsc': 0x37 + EXTENDED_KEY_OFFSET,
    'prtscr': 0x37 + EXTENDED_KEY_OFFSET,
    'scrolllock': 0x46,
    'pause': 0xC5,
    '`': 0x29,
    '1': 0x02,
    '2': 0x03,
    '3': 0x04,
    '4': 0x05,
    '5': 0x06,
    '6': 0x07,
    '7': 0x08,
    '8': 0x09,
    '9': 0x0A,
    '0': 0x0B,
    '-': 0x0C,
    '=': 0x0D,
    'backspace': 0x0E,
    'insert': 0x52 + EXTENDED_KEY_OFFSET,
    'home': 0x47 + EXTENDED_KEY_OFFSET,
    'pageup': 0x49 + EXTENDED_KEY_OFFSET,
    'pagedown': 0x51 + EXTENDED_KEY_OFFSET,
    # numpad
    'numlock': 0x45,
    'divide': 0x35 + EXTENDED_KEY_OFFSET,
    'multiply': 0x37,
    'subtract': 0x4A,
    'add': 0x4E,
    'decimal': 0x53,
    'numpadenter': 0x1C + EXTENDED_KEY_OFFSET,
    'numpad1': 0x4F,
    'numpad2': 0x50,
    'numpad3': 0x51,
    'numpad4': 0x4B,
    'numpad5': 0x4C,
    'numpad6': 0x4D,
    'numpad7': 0x47,
    'numpad8': 0x48,
    'numpad9': 0x49,
    'numpad0': 0x52,
    # end numpad
    'tab': 0x0F,
    'q': 0x10,
    'w': 0x11,
    'e': 0x12,
    'r': 0x13,
    't': 0x14,
    'y': 0x15,
    'u': 0x16,
    'i': 0x17,
    'o': 0x18,
    'p': 0x19,
    '[': 0x1A,
    ']': 0x1B,
    '\\': 0x2B,
    'del': 0x53 + EXTENDED_KEY_OFFSET,
    'delete': 0x53 + EXTENDED_KEY_OFFSET,
    'end': 0x4F + EXTENDED_KEY_OFFSET,
    'capslock': 0x3A,
    'a': 0x1E,
    's': 0x1F,
    'd': 0x20,
    'f': 0x21,
    'g': 0x22,
    'h': 0x23,
    'j': 0x24,
    'k': 0x25,
    'l': 0x26,
    ';': 0x27,
    "'": 0x28,
    'enter': 0x1C,
    'return': 0x1C,
    'shift': 0x2A,
    'shiftleft': 0x2A,
    'z': 0x2C,
    'x': 0x2D,
    'c': 0x2E,
    'v': 0x2F,
    'b': 0x30,
    'n': 0x31,
    'm': 0x32,
    ',': 0x33,
    '.': 0x34,
    '/': 0x35,
    'shiftright': 0x36,
    'ctrl': 0x1D,
    'ctrlleft': 0x1D,
    'win': 0x5B + EXTENDED_KEY_OFFSET,
    'winleft': 0x5B + EXTENDED_KEY_OFFSET,
    'alt': 0x38,
    'altleft': 0x38,
    ' ': 0x39,
    'space': 0x39,
    'altright': 0x38 + EXTENDED_KEY_OFFSET,
    'winright': 0x5C + EXTENDED_KEY_OFFSET,
    'apps': 0x5D + EXTENDED_KEY_OFFSET,
    'ctrlright': 0x1D + EXTENDED_KEY_OFFSET,
    # arrow key scancodes can be different depending on the hardware,
    # so I think the best solution is to look it up based on the virtual key
    # https://docs.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-mapvirtualkeya?redirectedfrom=MSDN
    'up': MapVirtualKey(0x26, MAPVK_VK_TO_VSC),
    'left': MapVirtualKey(0x25, MAPVK_VK_TO_VSC),
    'down': MapVirtualKey(0x28, MAPVK_VK_TO_VSC),
    'right': MapVirtualKey(0x27, MAPVK_VK_TO_VSC),
}

# C struct redefinitions

PUL = ctypes.POINTER(ctypes.c_ulong)


class KeyBdInput(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort),
                ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", PUL)]


class HardwareInput(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong),
                ("wParamL", ctypes.c_short),
                ("wParamH", ctypes.c_ushort)]


class MouseInput(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long),
                ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", PUL)]


class Input_I(ctypes.Union):
    _fields_ = [("ki", KeyBdInput),
                ("mi", MouseInput),
                ("hi", HardwareInput)]


class Input(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong),
                ("ii", Input_I)]


def set_key(key, pressed):
    """Press or release one key; report whether Windows accepted the event."""
    scan_code = KEYBOARD_MAPPING.get(key)
    if scan_code is None:
        return False
    flags = KEYEVENTF_SCANCODE | (0 if pressed else KEYEVENTF_KEYUP)
    if scan_code >= EXTENDED_KEY_OFFSET:
        scan_code -= EXTENDED_KEY_OFFSET
        flags |= KEYEVENTF_EXTENDEDKEY
    if key in {"up", "left", "down", "right"}:
        flags |= KEYEVENTF_EXTENDEDKEY
    extra = ctypes.c_ulong(0)
    payload = Input_I()
    payload.ki = KeyBdInput(0, scan_code, flags, 0, ctypes.pointer(extra))
    command = Input(ctypes.c_ulong(1), payload)
    return SendInput(1, ctypes.pointer(command), ctypes.sizeof(command)) == 1


def _send_mouse(dx, dy, data, flags):
    extra = ctypes.c_ulong(0)
    payload = Input_I()
    payload.mi = MouseInput(dx, dy, data, flags, 0, ctypes.pointer(extra))
    command = Input(ctypes.c_ulong(0), payload)
    return SendInput(1, ctypes.pointer(command), ctypes.sizeof(command)) == 1


def set_mouse_button(button, pressed):
    down, up = MOUSE_BUTTON_FLAGS[button]
    return _send_mouse(0, 0, 0, down if pressed else up)


def move_mouse(dx, dy):
    return _send_mouse(dx, dy, 0, MOUSEEVENTF_MOVE)


def scroll(clicks):
    return _send_mouse(0, 0, clicks * WHEEL_DELTA, MOUSEEVENTF_WHEEL)


def wheel_notches(clicks, interval=0.012):
    """Send ``abs(clicks)`` separate one-notch wheel events (signed).

    Genshin (via Windows input) treats one wheel event as a single notch no
    matter how large its delta is: a single event with delta ``n * 120`` moves
    the bag list only ~18px.  Sending ``abs(clicks)`` events with a ~12ms gap
    accumulates ~18px per notch, which is what the bag scanner relies on.
    """
    count = int(clicks)
    if count == 0:
        return True
    step = WHEEL_DELTA if count > 0 else -WHEEL_DELTA
    for index in range(abs(count)):
        if not _send_mouse(0, 0, step, MOUSEEVENTF_WHEEL):
            return False
        if interval and interval > 0 and index + 1 < abs(count):
            time.sleep(float(interval))
    return True


DWMWA_EXTENDED_FRAME_BOUNDS = 9


def _rect_tuple(rect):
    return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))


def get_window_rect(hwnd):
    """Return the window rectangle (left, top, right, bottom) in screen coordinates."""
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise ctypes.WinError(ctypes.get_last_error())
    return _rect_tuple(rect)


def get_visible_window_rect(hwnd):
    """Return the visible window bounds, excluding invisible resize borders.

    Windows Graphics Capture reports a window's visible bounds, which on
    Windows 10/11 exclude the drop shadow and invisible resize borders that
    GetWindowRect includes. Fall back to GetWindowRect when DWM is unavailable.
    """
    if _dwmapi is not None:
        rect = wintypes.RECT()
        result = _dwmapi.DwmGetWindowAttribute(
            hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect))
        if result == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return _rect_tuple(rect)
    return get_window_rect(hwnd)


def get_client_rect_on_screen(hwnd):
    """Return the client area rectangle in screen coordinates (excludes title bar/borders)."""
    rect = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        raise ctypes.WinError(ctypes.get_last_error())
    origin = wintypes.POINT(0, 0)
    if not user32.ClientToScreen(hwnd, ctypes.byref(origin)):
        raise ctypes.WinError(ctypes.get_last_error())
    width = int(rect.right - rect.left)
    height = int(rect.bottom - rect.top)
    return (int(origin.x), int(origin.y), int(origin.x) + width, int(origin.y) + height)


def get_cursor_pos():
    point = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        raise ctypes.WinError(ctypes.get_last_error())
    return (int(point.x), int(point.y))


def set_cursor_pos(x, y):
    return bool(user32.SetCursorPos(int(x), int(y)))


def set_cursor_clip(rect):
    """Confine the cursor to rect (screen coordinates), or None to release it."""
    if rect is None:
        return bool(user32.ClipCursor(None))
    left, top, right, bottom = (int(value) for value in rect)
    clip = wintypes.RECT(left, top, right, bottom)
    return bool(user32.ClipCursor(ctypes.byref(clip)))


def clamp_point_to_rect(x, y, rect, margin=1):
    """Return the nearest point at least ``margin`` pixels inside rect."""
    left, top, right, bottom = (int(value) for value in rect)
    min_x, max_x = left + margin, max(right - 1 - margin, left + margin)
    min_y, max_y = top + margin, max(bottom - 1 - margin, top + margin)
    return (min(max(int(x), min_x), max_x), min(max(int(y), min_y), max_y))


def clamp_cursor_to_rect(rect, margin=1):
    """Move the cursor back inside rect when it has left the game client area."""
    x, y = get_cursor_pos()
    target_x, target_y = clamp_point_to_rect(x, y, rect, margin)
    if (target_x, target_y) == (x, y):
        return True
    return set_cursor_pos(target_x, target_y)

# -*- coding: utf-8 -*-
"""Regenerate docs/screenshots/*.png from the GUI's --demo mode.

Usage:  python tools/capture_screenshots.py [page ...]
        python tools/capture_screenshots.py dashboard preview settings logs

Each page is launched in demo mode (sample stats + fake activity), brought to the
front, captured with its window frame and saved to docs/screenshots/<page>.png.
Windows only (uses Win32 + PIL ImageGrab)."""
import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes

from PIL import ImageGrab

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(PROJECT, "docs", "screenshots")
os.makedirs(OUT, exist_ok=True)
u = ctypes.windll.user32
k = ctypes.windll.kernel32
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


u.SetProcessDPIAware()


def find_gui():
    found = []

    def cb(hwnd, _):
        if u.IsWindowVisible(hwnd):
            n = u.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 2)
            u.GetWindowTextW(hwnd, buf, n + 2)
            if "TSB Auto Fisher - v" in buf.value:
                found.append(hwnd)
                return False
        return True

    u.EnumWindows(EnumWindowsProc(cb), 0)
    return found[0] if found else None


def focus(h):
    fg = u.GetForegroundWindow()
    t_fg = u.GetWindowThreadProcessId(fg, None)
    t_me = k.GetCurrentThreadId()
    u.AttachThreadInput(t_me, t_fg, True)
    u.ShowWindow(h, 9)
    u.BringWindowToTop(h)
    u.SetForegroundWindow(h)
    u.AttachThreadInput(t_me, t_fg, False)


def main():
    pages = sys.argv[1:] or ["dashboard", "preview", "settings", "logs"]
    for page in pages:
        proc = subprocess.Popen([sys.executable, os.path.join(PROJECT, "tsb_auto_fish_gui.py"),
                                 "--demo", "--page", page, "--geometry", "1180x760+370+150"],
                                cwd=PROJECT)
        h = None
        for _ in range(40):
            time.sleep(0.25)
            h = find_gui()
            if h:
                break
        if not h:
            print(page, "window not found")
            proc.kill()
            continue
        focus(h)
        time.sleep(1.4)
        focus(h)
        time.sleep(0.8)
        r = RECT()
        u.GetWindowRect(h, ctypes.byref(r))
        img = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=False)
        out = os.path.join(OUT, f"{page}.png")
        img.save(out)
        print(page, "->", out, img.size)
        proc.kill()
        proc.wait(timeout=5)
        time.sleep(0.4)


if __name__ == "__main__":
    main()

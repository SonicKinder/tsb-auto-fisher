#!/usr/bin/env python3
"""
TSB Auto Fisher -- a screen-vision bot for the 2026 Christmas fishing mechanic in
The Strongest Battlegrounds (Roblox).

It watches the game window (no game modification, no executor), reads the on-screen
fishing UI with numpy/OpenCV and sends mouse / keyboard input through Windows
SendInput, the same way a person would:

    IDLE      look for the "E ... Cast" prompt, hold E to cast
    WAIT_BITE wait for the red "!" above the head
    HOOK      left-click when the "!" appears
    REEL      hold / release the left mouse button to keep the teal zone on the fish
    AFTER     step forward (W) if the "E ... Cast" prompt is not back yet, then recast

Usage:
    python tsb_auto_fish.py                 run the bot (press F8 to stop, or Ctrl+C)
    python tsb_auto_fish.py --monitor       detection only, no input (calibration)
    python tsb_auto_fish.py --seconds 60    stop after N seconds
    python tsb_auto_fish.py --max-catches 3 stop after N catches

Requirements:
    pip install pillow numpy opencv-python-headless

Keep the Roblox window in the foreground and the character standing at the lake
facing the water; do not move the mouse or type while the bot runs.

Background input mode (--background): keys and clicks are posted straight to the
Roblox window (PostMessage) instead of the global SendInput stream, so Roblox can
stay behind your other windows and you keep using your real mouse and keyboard
while the bot fishes. Keep the window open/un-minimised (covered is fine).
"""

import argparse
import base64
import csv
import ctypes
import json
import math
import os
import queue
import re
import sys
import threading
import time
import urllib.request
from ctypes import wintypes

import cv2
import numpy as np
from PIL import Image, ImageGrab

# ----------------------------------------------------------------------------
# Screen regions (1920x1080 Roblox window at 0,0)
# ----------------------------------------------------------------------------
# Reeling HUD search area. Deliberately wide: it covers both the classic OUTWARD view (small HUD
# around x 700-950, y 390-800) and the close-up INWARD view (big HUD around x 535-720, y 335-990).
HUD_BBOX = (480, 300, 1060, 1000)
CTX_BBOX = (560, 16, 1400, 935)        # around the character: "!" marker + interact prompt
# Red "!" bite-marker search boxes in screen coordinates (x0, y0, x1, y1).
BANG_RECT_FAR = (850, 330, 1080, 560)      # outward view: small marker above the head
BANG_RECT_CLOSE = (700, 20, 1240, 660)     # inward close-up: huge marker (bar can reach the top)
BANG_SUB = (BANG_RECT_FAR[0] - CTX_BBOX[0], BANG_RECT_FAR[1] - CTX_BBOX[1],
            BANG_RECT_FAR[2] - CTX_BBOX[0], BANG_RECT_FAR[3] - CTX_BBOX[1])       # CTX-relative (far)
BANG_SUB_CLOSE = (BANG_RECT_CLOSE[0] - CTX_BBOX[0], BANG_RECT_CLOSE[1] - CTX_BBOX[1],
                  BANG_RECT_CLOSE[2] - CTX_BBOX[0], BANG_RECT_CLOSE[3] - CTX_BBOX[1])  # CTX-relative (close)

# "OPEN PRESENT" button that appears at the bottom-centre of the screen when a
# present is caught (next to the "GIFT" button, which we must NOT press).
# Measured on the 1920x1080 window: button box x 772..1014, y 894..939; text 825..962 x 908..927.
PRESENT_REGION = (760, 880, 1160, 955)
PRESENT_CLICK = (893, 917)             # centre of the OPEN PRESENT button
PRESENT_MIN_SCORE = 0.70
PRESENT_REEVAL = 0.25                  # s between OPEN PRESENT checks
PRESENT_CLICK_GAP = 0.45               # s to wait after clicking OPEN PRESENT
PRESENT_MAX_CLICKS = 6

# ----------------------------------------------------------------------------
# Tuning
# ----------------------------------------------------------------------------
BANG_MIN_AREA = 700              # min area (px) of the red "!" bar component
BANG_MIN_H = 48                  # min height (px) of the "!" bar component
BANG_MIN_W = 13                  # min width (px) of the "!" bar component
BANG_ASPECT = (1.9, 5.0)         # allowed height/width ratio of the "!" bar component
BANG_CLOSE_MIN_AREA = 3000       # close-up view: the marker is much bigger (bar ~60x285 px)
BANG_CLOSE_MIN_W = 28
BANG_CLOSE_MIN_H = 85
BANG_CLOSE_ASPECT = (1.7, 6.0)
PROMPT_MIN_SCORE = 0.66          # template-match score that means an "E" prompt is visible
LAKE_WORD_MIN_SCORE = 0.70       # score for the word "Lake" next to the E badge (filters
                                 # out other E prompts such as "Snowball Pick up")
PROMPT_SCALES = (0.80, 0.90, 1.00, 1.15, 1.30, 1.45, 1.65, 1.90, 2.20)   # up to the close-up view
PROMPT_REEVAL = 0.20             # s between prompt template checks

CAST_HOLD = 0.85                 # s to hold E when casting
CAST_RETRIES = 3                 # E holds to try when the prompt is still visible afterwards
CAST_CONFIRM_DELAY = 0.30        # s after the E hold before checking that the cast started
WAIT_BITE_TIMEOUT = 16.0         # s without a bite before declaring STUCK
HOOK_HOLD = 0.05                 # s the hook click is held
HOOK_MAX_CLICKS = 4
HOOK_WAIT_TIMEOUT = 2.5          # s to wait for the bar after hooking
REEL_MIN_DURATION = 0.30         # a "bar" that vanishes faster than this was a false alarm
DEBUG_SHOTS = True               # save debug_*.jpg screenshots on bite / reel start

LOOKAHEAD = 0.12                 # s of velocity look-ahead for the reel controller
DEADBAND = 2.5                   # px of error before changing mouse state
RARE_BOX_RATIO = 0.22            # a catch counts as RARE when its teal box height is <= this fraction
                                 # of the reel track height (the smaller the box, the rarer the fish;
                                 # tunable: config "tuning" -> rare_box_ratio)
EMA_V = 0.55                     # smoothing of the zone velocity
EMA_VF = 0.35                    # smoothing of the fish velocity

AFTER_SETTLE = 0.35              # s to wait before checking the prompt after a catch
# Reeling a fish in nudges the character back from the bank a little. Recovery after a
# catch is W ONLY - the bot never presses S here (S walks away from the lake). Short
# progressive W steps, each followed by a prompt check, so the bot stops the moment the
# "E Lake" prompt is back instead of overshooting into the water.
AFTER_CATCH_W = 0.075            # s of the first W nudge right after a catch (tiny tap;
                                 # tunable per run: config "tuning" -> after_catch_w_s)
AFTER_W_STEPS_REST = (0.075, 0.10, 0.10, 0.125, 0.15, 0.20)   # s of W for the following steps
AFTER_W_STEPS = (AFTER_CATCH_W,) + AFTER_W_STEPS_REST
W_STEP_GAP = 0.50                # s between recovery steps
AFTER_TIMEOUT = 8.0              # s before declaring STUCK

STUCK_SCREENSHOT_EVERY = 6.0     # s
STUCK_W_GAP = 1.6                # s between recovery steps while stuck
STUCK_E_GAP = 3.5                # s between E holds while stuck
STUCK_W_STEPS = (0.10, 0.20, 0.30, 0.45)   # s of W per STUCK step - W only, never S

# ----------------------------------------------------------------------------
# Tamper detection / relog / private server / Discord webhook
# ----------------------------------------------------------------------------
PLACE_ID = 10449761463                       # The Strongest Battlegrounds
# When frozen into a single-file exe (PyInstaller) keep config/logs next to the exe.
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "tsb_auto_fish_config.json")

RELOG_AFTER_TAMPERS = 2          # tamper events before rejoining the game
PRIVATE_AFTER_RELOGS = 2         # rejoins before switching to the private server
STUCK_RECOVER_TIME = 12.0        # s of local recovery attempts before rejoining
LAKE_FIND_TIMEOUT = 120.0        # s to wait for the lake prompt ("Lake Cast") after a rejoin
RELOG_LOAD_WAIT = 12.0           # s to let Roblox load after a rejoin
PAUSE_REFOCUS_AFTER = 8.0        # s paused with Roblox in the background before refocusing it

VK_LMB = 0x01
VK_E = 0x45
VK_I = 0x49
VK_O = 0x4F
VK_S = 0x53
VK_W = 0x57
VK_F8 = 0x77

# ----------------------------------------------------------------------------
# Background input backend (PostMessage) -- the same technique as winput / pygb:
# key & mouse messages are posted straight into the Roblox window's queue, so the
# game receives them without being the foreground window and the real mouse and
# keyboard are never touched.
# ----------------------------------------------------------------------------
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
MK_LBUTTON = 0x0001
MK_MBUTTON = 0x0010
# keys whose WM_KEY* lParam carries the "extended key" bit (bit 24)
EXTENDED_VKS = frozenset((0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E,
                          0x5B, 0x5C, 0x5D, 0x6F, 0x90, 0xA3, 0xA5))

# Grayscale 35x36 template of the "E" key badge on the interact prompt
TPL_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAACMAAAAkCAAAAAAmt9w9AAADf0lEQVQ4EWXBS4iVZRgH8Of/Pt/tnG/OXEttoJ0gRCht2hSIQas2rSpsrDkz5zg6tSkojFpURGAohpOWnjEsWhS5aFXbkNqFLQwh3VhITjXO7Vy+73svz9PiGDT2++HJB9KKWdnSEGhI4ljKkqLqt5s4OIoK3idMQ0pDgUkAWzS2bmLBllEOJ0rbGSGm4MRnXTS1puu1x/fvpnvduHxlk7TKDA7VfG/3M/vE0JDSkISEfv7m10RthKZnfvWh7he/BC8EUvpXvvfZ/PqHmybEaObl/pmV4xuJBAVI6S6Ni12v7fj0xwEB7QLvPvj1l9OVKABSugs+Xn/64PXjFTu0thrL5evOOxDoP5KVHYk5rTNkKsym9pOkCRsDREoKGopKzdxFWSjU41CsS/WjW/d3AVUlKA3JSOjG52jRWsaLbnLJLXgGoEKA0JAIu9GPaSbqZzhs3Wf8/K7bKaBCxgQa0sSCz+Il36thVs0ytQQUGH5k7QnvwVe5a0giwbKZCyJoqrlA8wLxSdyLd7zd60/cWforYRFWdLgZRDCvpkNtAVtJB27n6TdWZPzOWOFZWNHhZhBBS9GhtkJiy5Fmx9/q9Y0fG0RBWdAxc0ECWooOtRV21DpjGicHfXP10kYmRqKAZZqXENBSWqYWAVwRucbZpQKrf2SJemGhDrU0eLQFHWqrIe/zyOcnjpX9YoT6NRIW6lDLeI/DQh1qk1Ej5GjsgzO3MmwUAIQDOjQfBYcF5z73r6yP6aBWpuXO92JS987mwBiXlPmJehsIaPvaGWqbfsyNzZhXp7cUU7caaiCSuvPUjKA4sjl1qnizZAxSCTVn61pK7h0HNAb2XLZooWhp9hEdKUytxyOFzbmfaJlXqHnHZXae5pgEL4yvXsjaiQ9pARYu6iJGWDynNqqftItGA2az3gV89d2oq/dd3SgqQb07opaqenFgJnrZGot5jJzq2/fXjTDTwGYUA4OYKF8bG1+crhaiqMKc8cf20NqlG2smhLqIxtbm5KjYM/3UNF1bqpIKC92xR2epSun/tkbp4g+uYdHONvKje6nIaLvACPzTsk+cRRP1wX3PPaKgewSmK99em/SVwWJXJ3u1fQd203bd6O/vL+vEqqYJmqNbwTeqmqPtEunn6brPmCzalZnqGqeGthM4MMeufvtPPPYw9w1XEwVth954uuZrVP6+8g/I8+qCR7w1LgAAAABJRU5ErkJggg=="
)

# Grayscale 137x19 template of the white "OPEN PRESENT" text on its dark button
OPEN_PRESENT_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAIkAAAATCAAAAACBsnEwAAAGAklEQVRIDW3Bf4zXdQHH8efrAN/fgxajvt9aqHM53UK5S6z1/ToQ2bzjcNKALUhlQOwUggKc0NIgp3/0h80WcmJEMPmVpwEhx6QO51RuGhfIvO+XAkJgCM7Stc/ngg8e7O776vP9yIVzPR7Kic8wwohBRgZkCxCfZVFj2RKDDKLGVWQkEEZGVhVVkRCDDCJlVA+WLWEZhMWnjDAYgYwsi//L1BkwAgzIgIwtyWDXISOTqqI6LDIWKQur3mAQ4nOMMP8jjDDi84yoMQIDMgioCiNhQFhgZFdVB4irjFAOfO0jU667VPn9tn4gCjDw0Zld6/sgDmTGniQOzOiEtlZKPUYiCjDw0Zld6y/hOID/fXbvM+fR7mYyizeZb/5swhfO/mnNORwHMmNPEgemd0Lbg5TKnXdyxaw9qodJL36RmjdnXoAokNk/tZ8okBl70r2BcgnaWimVbclxILN/aj9RIFO5q4/dzWQWb2L+syJ14d6DRIFMw3vEgZ47TNuDlMqdd3LFrD2qZ/Q7Izn651GzhrNtAUShb/Y1Ny/N09pOFC6vJLW1170B5uykrZVSmZTj0Df7mpuX5mltJwp9s4fcsPR6VjxHRxNrzhm9dnTkqXp2nr51yuHmPqJweRWpLb3EAebsUFsrpfKM6zz6YU6tM3tPKcdTS3nrnn7G7R/ixhOKQ1LAM7ew/mHHISlgauJwcfiJ2wfaWimVqYlCkkczN/O7ZUQhKeApu/jDPHU0MeEwVpWJ+9jfIsZ9+KEch6SAkXFvuDj8xLhqWyvFskxjN12ThVGOyk20dAGbZ/LTZxSHpGDu3cHGJY5DkudTcdg+Y+jiTasXUCpTE4Ukb6buYOMSopDk0aS9vPQD9jQx/rCqFjcd4ZMVL1zCyHFI8oDAcdg+Y+iizasXUCwjN3bT1YKFckPOi1F9gkW/YvMPFYWkMHTMb29j8SbHgZqFWyEK7UNmnWt4YhmlMinHIckPu2XdbSzeRBSS/NBv/ObbPLaajmZqtj4kv3I3RC9sOIaIAjULt0Ac2ofMOtfwxDJKZaChm64WsJUb+U8ufIXU97bwx9mKApm/j7/kOFCzYCvEYd/jB1g+ahWlHoGJA5mj4/uqvYHM+8VedzRTs+0hGLluOlBd95MqcaBmwVaIw77HD7D8SyspVoCGbrpaMCg35D915C8CP/4lz/+IKJDqf3n5xyYOlx8FXj8movD23S9OO732aUo9AisKpPpfXv4xjgM1f5l/RnQ08euzcOwNMI0Lvz8CHltNHC4/Crx+HKLwdlP7tNNrn6ZYwTR209WCheo5dAvTXrV46bs8so4o9M0d+ODUBcBxSPIgUlHoKY05VNd+P8WySEWhb+7AB6fOC4hC3+yxT3LoLsPuZiYcxgiTGvmLVg5OJA5JHkQqCj13jDlY134/xbJRYzddzchSPT9/jL+2XKL4Wl3/re8rCkkBk4lDkkcYKw7lEhseSEZQrAAmDknB1IgoJAXeGsf8dtd1NDPhsGXhObmNVX2ri6O3E4ckL1JyFCpFNjyQjKBYttTQTVczdZZyyr9T4PgrX55Vz/plEIekgEmJKFxeSarzPaJQKfrGd4dBqUdg4pDkyYgoJAU37eFc40XtaWLNWZkjb0zqGHb81YHpN7B2BXG4vIpU5z8UhUqRr787DIplROMBuiaTUr1V2jmKmn33fQJxSPIgC4gCmbk7iEKliJ9thWIFDHFICpgaRSHJW50TefIpdzST2bDkvufqqTnaFDkOZOZtJwqVIrS1QrGMaOimazIp5ZC/uvye6/vKm9urQBySPCALokBm3nbHoVwUo4/kKJUtQxySgrEERCHJy995kwsN/9rdTGbDEq5d1HJj3Ylday5CFMjM204UyiX42t9yFCtAQzddk0kpJ1K2SAnMIJEyssC2JDACDAILgxhkGRA1JmUydWRsWYCMMDLCAoxIKYcAk5JlrhKDLIOwTEoYRI0RFhaYKwQGgUkZCbBMjcCkBBhLZIxQjitkQCYlI2PJCJMS2EhgagTCYLkqAZZMRoCFESYlwALLImXEVUaABf8FCD3Y0LspdJgAAAAASUVORK5CYII=="
)

# Grayscale 31x17 template of the word "Lake" on the interact prompt (first line)
TPL_LAKE_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAB8AAAARCAAAAAAAzyiVAAABXklEQVQoFUXBP0iUcQDG8e/DBb53wRH9gVcLgn4vSEEQJDoZpODY7BJSS0O09Po2RsMLdzS0VC46HWpT0Ba4iEhDS0tQmwgeFHVvEVzCuTy93Xnn56PAfzJiyGJEARlkWYxYHFNiBsSQhcWAApXrX44AYUHt5i4WIwpEzbyDMALHyxkgAxagQNTMC0PlUn2/S5xmXKh8Z/zct4KSElcbeWHVH1V6Z1+24zSbeLi6v3ijffndB0CBaiPvIF/7ylL3bZw+e7z1cfJe3r3y4GkPFKg28gI0PzlW32vFT37vbbBw+ye6+KINCkTNvIDphc0/s/VWvPz+1vO/c1NvgB89UKDaWPkFU1df1+4XrTjN7kZr4+n654nznwAFjTUpvVo80zk41YrTLMp2d2buREfbW0YKAgOidsiQ4PShKSmxMCVxQvRZKCDTJwaEQRZYKMEcEwMyAgsjJWBKMuKETN8/RLZ2e9EKSIEAAAAASUVORK5CYII="
)

STOP = False
STOP_EVENT = threading.Event()   # set by the GUI to stop a running session
PAUSE_OK_HWNDS = set()           # foreground windows (e.g. the GUI panel) that pause without refocusing Roblox
USER32 = ctypes.windll.user32
ULONG_PTR = ctypes.c_size_t


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


# ----------------------------------------------------------------------------
# Win32 input / window helpers
# ----------------------------------------------------------------------------
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _send_input(inp):
    USER32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def box_ratio_median(ratios):
    """Median of the per-frame (teal box height / track height) samples of one reel, or None."""
    if not ratios:
        return None
    srt = sorted(ratios)
    return srt[len(srt) // 2]


def cfg_number(section, key, default, lo, hi):
    """Numeric config value clamped to [lo, hi], or `default` when missing / invalid."""
    try:
        v = float((section or {}).get(key, default))
    except (TypeError, ValueError, AttributeError):
        return float(default)
    if v != v:                       # NaN
        return float(default)
    return float(max(lo, min(hi, v)))


# ----------------------------------------------------------------------------
# Discord webhook (optional, non-blocking)
# ----------------------------------------------------------------------------
class Webhook:
    """Posts short messages to a Discord webhook URL from a background thread."""

    def __init__(self, url=""):
        self.url = (url or "").strip()
        self.q = queue.Queue(maxsize=200)
        self.enabled = self.url.startswith("https://discord.com/api/webhooks/") or \
            self.url.startswith("https://discordapp.com/api/webhooks/")
        if self.url and not self.enabled:
            print("webhook disabled: URL does not look like a Discord webhook URL")
        if self.enabled:
            threading.Thread(target=self._worker, daemon=True).start()

    def send(self, content):
        if not self.enabled:
            return
        try:
            self.q.put_nowait(content)
        except queue.Full:
            pass

    def _worker(self):
        while True:
            content = self.q.get()
            try:
                data = json.dumps({"username": "TSB Auto Fisher",
                                   "content": content[:1900]}).encode("utf-8")
                req = urllib.request.Request(
                    self.url, data=data,
                    headers={"Content-Type": "application/json",
                             "User-Agent": "tsb-auto-fish/1.0"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    resp.read()
            except Exception as exc:  # noqa: BLE001
                print("webhook error:", exc, flush=True)


# ----------------------------------------------------------------------------
# Roblox deep links (rejoin / private server)
# ----------------------------------------------------------------------------
def build_roblox_uri(link="", place_id=PLACE_ID):
    """Turn a private-server link (or roblox:// URI) into a launchable Roblox URI.

    Accepts:
      roblox://...                                                  (used as-is)
      https://www.roblox.com/share?code=<code>&type=Server          (new share links)
      https://www.roblox.com/games/<id>/...?privateServerLinkCode=<code>   (legacy links)
      https://www.roblox.com/games/<id>/...                         (public server)
    Returns a roblox:// URI string, or "" if the link is not usable.
    """
    link = (link or "").strip()
    if not link:
        return ""
    if link.lower().startswith("roblox://"):
        return link
    if "roblox.com/share" in link.lower():
        m = re.search(r"[?&]code=([A-Za-z0-9_\-]+)", link)
        if not m:
            return ""
        t = re.search(r"[?&]type=([A-Za-z]+)", link)
        typ = t.group(1) if t else "Server"
        # what the roblox.com/share page itself hands to the Roblox client
        return f"roblox://navigation/share_links?code={m.group(1)}&type={typ}"
    m = re.search(r"[?&]privateServerLinkCode=([^&#]+)", link)
    if m:
        return f"roblox://experiences/start?placeId={place_id}&linkCode={m.group(1)}"
    m = re.search(r"/games/(\d+)", link)
    if m:
        return f"roblox://experiences/start?placeId={m.group(1)}"
    return ""


def launch_uri(uri):
    """Open a URL / deep link with the Windows shell (non-blocking)."""
    try:
        res = ctypes.windll.shell32.ShellExecuteW(None, "open", uri, None, None, 1)
        return res > 32
    except Exception:  # noqa: BLE001
        return False


# PostMessageW gets a 64-bit LPARAM (key-up lParam has bit 31 set), so give ctypes
# explicit prototypes instead of letting it guess 32-bit C ints.
USER32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
USER32.PostMessageW.restype = wintypes.BOOL


class Input:
    """Debounced input wrapper (mouse + keys) with two delivery backends.

    backend="sendinput"   classic global SendInput: moves the real cursor and needs the
                          game to be the foreground window.
    backend="background"  Win32 window messages posted straight to the target HWND
                          (PostMessage). Keys and clicks reach Roblox without it being
                          in front and the real mouse/keyboard are never touched.
                          Limitation: relative mouse look (RMB camera) is raw input and
                          cannot be posted, so look_rel() is unavailable in this mode.
    """

    def __init__(self, backend="sendinput", hwnd=None):
        self.lmb = False
        self.rmb = False
        self.keys = set()
        self.backend = backend
        self.background = backend == "background"
        self.hwnd = hwnd
        self._client = None          # client-area mouse position used by posted mouse msgs
        self._safe_client = None

    # ------------------------------------------------------------ background backend
    def set_target(self, hwnd):
        """(Re)bind the background backend to a top-level window handle."""
        self.hwnd = hwnd
        self._safe_client = None
        if self.background and hwnd:
            self.post_mouse_move(*self._safe_pos())

    def _safe_pos(self):
        """Client-area coordinates of SAFE_CURSOR (the harmless 3D-view spot)."""
        if self._safe_client is None:
            self._safe_client = (self._screen_to_client(*SAFE_CURSOR) if self.hwnd
                                 else (int(SAFE_CURSOR[0]), int(SAFE_CURSOR[1])))
        return self._safe_client

    def _screen_to_client(self, x, y):
        p = POINT(int(x), int(y))
        if self.hwnd and USER32.ScreenToClient(self.hwnd, ctypes.byref(p)):
            return int(p.x), int(p.y)
        return int(x), int(y)

    @staticmethod
    def _pack_xy(x, y):
        return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)

    def _post(self, msg, wparam, lparam):
        if not self.hwnd:
            self.hwnd = find_roblox_window()
        if not self.hwnd:
            return False
        return bool(USER32.PostMessageW(self.hwnd, msg, wparam, lparam))

    @staticmethod
    def _key_lparam(vk, up=False):
        """WM_KEYDOWN/WM_KEYUP lParam: repeat=1, scan code, extended bit, up transition/prev-state."""
        scan = USER32.MapVirtualKeyW(vk, 0) & 0xFF
        lp = 1 | (scan << 16)
        if vk in EXTENDED_VKS:
            lp |= 1 << 24
        if up:
            lp |= (1 << 30) | (1 << 31)
        return lp

    def post_mouse_move(self, cx, cy):
        """Post WM_MOUSEMOVE with client coordinates (cx, cy) to the bound window."""
        self._client = (int(cx), int(cy))
        return self._post(WM_MOUSEMOVE, 0, self._pack_xy(cx, cy))

    def mouse_move_screen(self, x, y):
        """Background backend: move the window's virtual pointer to screen point (x, y)."""
        return self.post_mouse_move(*self._screen_to_client(x, y))

    # ------------------------------------------------------------ buttons (both backends)
    def lmb_down(self):
        if self.lmb:
            return
        if self.background:
            if self._client is None:
                self._client = self._safe_pos()          # set_target/safe_cursor hovered there
            self._post(WM_LBUTTONDOWN, MK_LBUTTON, self._pack_xy(*self._client))
            self.lmb = True
            return
        inp = INPUT(type=0)
        inp.u.mi = MOUSEINPUT(0, 0, 0, 0x0002, 0, 0)  # LEFTDOWN
        _send_input(inp)
        self.lmb = True

    def lmb_up(self):
        if not self.lmb:
            return
        if self.background:
            cx, cy = self._client if self._client is not None else self._safe_pos()
            self._post(WM_LBUTTONUP, 0, self._pack_xy(cx, cy))
            self.lmb = False
            return
        inp = INPUT(type=0)
        inp.u.mi = MOUSEINPUT(0, 0, 0, 0x0004, 0, 0)  # LEFTUP
        _send_input(inp)
        self.lmb = False

    def rmb_down(self):
        if self.background:
            # Never post WM_RBUTTONDOWN: it would make Roblox capture the REAL cursor for
            # raw-input mouse look - exactly what background mode must not do.
            return
        if not self.rmb:
            inp = INPUT(type=0)
            inp.u.mi = MOUSEINPUT(0, 0, 0, 0x0008, 0, 0)  # RIGHTDOWN
            _send_input(inp)
            self.rmb = True

    def rmb_up(self):
        if self.background:
            return
        if self.rmb:
            inp = INPUT(type=0)
            inp.u.mi = MOUSEINPUT(0, 0, 0, 0x0010, 0, 0)  # RIGHTUP
            _send_input(inp)
            self.rmb = False

    def mouse_move_rel(self, dx, dy=0):
        """Relative mouse move (rotates the camera while RMB is held in Roblox)."""
        if self.background:
            return                       # relative look is raw input: cannot be posted
        inp = INPUT(type=0)
        inp.u.mi = MOUSEINPUT(int(dx), int(dy), 0, 0x0001, 0, 0)  # MOVE (relative)
        _send_input(inp)

    # ------------------------------------------------------------ keys (both backends)
    def key_down(self, vk):
        if vk in self.keys:
            return
        if self.background:
            self._post(WM_KEYDOWN, vk, self._key_lparam(vk))
            self.keys.add(vk)
            return
        scan = USER32.MapVirtualKeyW(vk, 0)
        inp = INPUT(type=1)
        inp.u.ki = KEYBDINPUT(vk, scan, 0x0008, 0, 0)  # SCANCODE
        _send_input(inp)
        self.keys.add(vk)

    def key_up(self, vk):
        if vk not in self.keys:
            return
        if self.background:
            self._post(WM_KEYUP, vk, self._key_lparam(vk, up=True))
            self.keys.discard(vk)
            return
        scan = USER32.MapVirtualKeyW(vk, 0)
        inp = INPUT(type=1)
        inp.u.ki = KEYBDINPUT(vk, scan, 0x0008 | 0x0002, 0, 0)  # SCANCODE | KEYUP
        _send_input(inp)
        self.keys.discard(vk)

    def release_all(self):
        self.lmb_up()
        self.rmb_up()
        for vk in list(self.keys):
            self.key_up(vk)


def find_roblox_window():
    """HWND of the visible Roblox player window (title 'Roblox', class 'Roblox')."""
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found = []

    def cb(hwnd, _):
        if not USER32.IsWindowVisible(hwnd):
            return True
        n = USER32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        USER32.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value.strip() != "Roblox":
            return True
        cls = ctypes.create_unicode_buffer(64)
        USER32.GetClassNameW(hwnd, cls, 64)
        if cls.value in ("Roblox", "WINDOWSCLIENT"):
            found.append(hwnd)
            return False
        return True

    USER32.EnumWindows(EnumWindowsProc(cb), 0)
    return found[0] if found else None


def roblox_client_rect():
    """Screen rect (left, top, right, bottom) of the Roblox window's client area, or None."""
    hwnd = find_roblox_window()
    if not hwnd:
        return None

    class _RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                    ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

    class _POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    r = _RECT()
    if not USER32.GetClientRect(hwnd, ctypes.byref(r)):
        return None
    pt = _POINT(0, 0)
    if not USER32.ClientToScreen(hwnd, ctypes.byref(pt)):
        return None
    if r.right < 100 or r.bottom < 100:
        return None
    return (pt.x, pt.y, pt.x + r.right, pt.y + r.bottom)


# ----------------------------------------------------------------------------
# Window capture: Windows Graphics Capture (windows-capture package)
#   Captures the Roblox window's own pixels through DWM:
#     - the control panel, other windows and the taskbar never appear in the capture
#     - no white flashes / flicker (PrintWindow on the Roblox swapchain causes those)
#     - keeps working while other windows overlap the game
#   Falls back to ImageGrab screen grabs automatically when the package is missing.
# ----------------------------------------------------------------------------
_WGC = {"cap": None, "ctl": None, "buf": None, "t": 0.0, "hwnd": None, "rect": None,
        "closed": True, "failed": False, "last_check": 0.0, "lock": threading.Lock()}


def wgc_ensure():
    """Make sure the Roblox window is being captured. Returns True while frames flow."""
    w = _WGC
    if w["failed"]:
        return False
    now = time.time()
    if w["buf"] is not None and not w["closed"] and now - w["last_check"] < 1.0:
        return True
    with w["lock"]:
        w["last_check"] = time.time()
        hwnd = find_roblox_window()
        if not hwnd:
            return False
        if w["cap"] is not None and w["hwnd"] == hwnd and not w["closed"] and w["buf"] is not None:
            return True
        try:
            from windows_capture import WindowsCapture
        except Exception:  # noqa: BLE001
            w["failed"] = True
            print("windows-capture is not installed -> falling back to screen grabs "
                  "(pip install windows-capture)", flush=True)
            return False
        rect = roblox_client_rect()
        try:
            cap = WindowsCapture(cursor_capture=False, draw_border=False, window_hwnd=hwnd,
                                 minimum_update_interval=16, dirty_region=False)

            @cap.event
            def on_frame_arrived(frame, capture_control):
                try:
                    arr = frame.frame_buffer[:, :, :3].copy()   # BGR, must be copied inside the callback
                except Exception:  # noqa: BLE001
                    return
                with w["lock"]:
                    w["buf"] = arr
                    w["t"] = time.time()

            @cap.event
            def on_closed():
                with w["lock"]:
                    w["closed"] = True
                    w["buf"] = None

            ctl = cap.start_free_threaded()
        except Exception as exc:  # noqa: BLE001
            print("WGC capture failed to start:", exc, flush=True)
            w["failed"] = True
            return False
        w.update({"cap": cap, "ctl": ctl, "buf": None, "t": 0.0, "hwnd": hwnd, "rect": rect, "closed": False})
        return True


def wgc_frame():
    """Latest WGC frame as (bgr_array, timestamp, client_rect), or None."""
    w = _WGC
    with w["lock"]:
        if w["buf"] is None or w["closed"]:
            return None
        return w["buf"], w["t"], w["rect"]


def wgc_image():
    """Latest captured frame of the Roblox window as a PIL RGB image (whole client area), or None."""
    wgc_ensure()
    fr = wgc_frame()
    if fr is None:
        return None
    arr, _t, _rect = fr
    return Image.fromarray(np.ascontiguousarray(arr[:, :, ::-1]))


def wgc_stop():
    """Stop the WGC capture thread (call before the process exits for a clean shutdown)."""
    w = _WGC
    with w["lock"]:
        ctl = w.get("ctl")
        w.update({"ctl": None, "cap": None, "buf": None, "closed": True, "hwnd": None})
    try:
        if ctl is not None:
            ctl.stop()
    except Exception:  # noqa: BLE001
        pass


class UserInputWatcher:
    """Tracks REAL mouse/keyboard activity (low-level hooks, ignoring events injected by
    SendInput) so the bot can step aside while you use the PC and resume once you are idle."""

    def __init__(self):
        self.last_input = 0.0
        self._started = False
        self._kb = None
        self._ms = None
        self._hkb = None
        self._hms = None

    def start(self):
        if self._started:
            return
        self._started = True
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        """Remove the hooks (call before the process exits)."""
        try:
            if self._hkb and USER32.UnhookWindowsHookEx(self._hkb):
                self._hkb = None
            if self._hms and USER32.UnhookWindowsHookEx(self._hms):
                self._hms = None
        except Exception:  # noqa: BLE001
            pass

    def _run(self):
        try:
            WH_KEYBOARD_LL = 13
            WH_MOUSE_LL = 14
            HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

            class _KBD(ctypes.Structure):
                _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                            ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

            class _MS(ctypes.Structure):
                _fields_ = [("pt", POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                            ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

            watcher = self

            def kb_proc(nCode, wParam, lParam):
                if nCode == 0:
                    try:
                        kb = ctypes.cast(lParam, ctypes.POINTER(_KBD)).contents
                        if not (kb.flags & 0x10):            # LLKHF_INJECTED -> our own SendInput
                            watcher.last_input = time.time()
                    except Exception:  # noqa: BLE001
                        pass
                return 0                                     # return value is ignored for LL hooks

            def ms_proc(nCode, wParam, lParam):
                if nCode == 0:
                    try:
                        ms = ctypes.cast(lParam, ctypes.POINTER(_MS)).contents
                        if not (ms.flags & 0x01):            # LLMHF_INJECTED -> our own SendInput
                            watcher.last_input = time.time()
                    except Exception:  # noqa: BLE001
                        pass
                return 0

            u32 = ctypes.WinDLL("user32", use_last_error=True)
            u32.SetWindowsHookExW.restype = ctypes.c_void_p
            u32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wintypes.DWORD]
            u32.UnhookWindowsHookEx.restype = wintypes.BOOL
            u32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
            self._kb = HOOKPROC(kb_proc)
            self._ms = HOOKPROC(ms_proc)
            self._hkb = u32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kb, None, 0)
            self._hms = u32.SetWindowsHookExW(WH_MOUSE_LL, self._ms, None, 0)
            msg = wintypes.MSG()
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
        except Exception:  # noqa: BLE001
            pass


USER_INPUT = UserInputWatcher()
USER_IDLE_RESUME = 12.0          # s without real user input before the bot takes over again


def stop_requested():
    global STOP
    if STOP or STOP_EVENT.is_set():
        return True
    if USER32.GetAsyncKeyState(VK_F8) & 0x8000:
        return True
    return False


def refocus_roblox(hwnd):
    """Try to bring the Roblox window to the foreground (for unattended running)."""
    try:
        if USER32.GetForegroundWindow() == hwnd:
            return True
        fg = USER32.GetForegroundWindow()
        t_fg = USER32.GetWindowThreadProcessId(fg, None) if fg else 0
        t_me = ctypes.windll.kernel32.GetCurrentThreadId()
        if t_fg:
            USER32.AttachThreadInput(t_me, t_fg, True)
        USER32.ShowWindow(hwnd, 9)
        USER32.BringWindowToTop(hwnd)
        USER32.SetForegroundWindow(hwnd)
        if t_fg:
            USER32.AttachThreadInput(t_me, t_fg, False)
        if USER32.GetForegroundWindow() == hwnd:
            return True
        # ALT-key trick (Windows lets a process that received input set the foreground)
        USER32.keybd_event(0x12, 0, 0, 0)
        USER32.SetForegroundWindow(hwnd)
        USER32.keybd_event(0x12, 0, 2, 0)
        return USER32.GetForegroundWindow() == hwnd
    except Exception:  # noqa: BLE001
        return False


# ----------------------------------------------------------------------------
# Vision
# ----------------------------------------------------------------------------
def grab(bbox):
    """Grab a screen region of the Roblox window. Prefers the newest WGC frame (Roblox's own
    pixels: unaffected by overlapping windows and without any flicker); falls back to an
    ImageGrab screen grab when WGC is unavailable or the frame is stale."""
    wgc_ensure()
    fr = wgc_frame()
    if fr is not None and time.time() - fr[1] < 0.25:
        arr, _t, rect = fr
        rect = roblox_client_rect() or rect
        h, w = arr.shape[0], arr.shape[1]
        if rect and (rect[2] - rect[0]) == w and (rect[3] - rect[1]) == h:
            x0, y0, x1, y1 = bbox
            lx0, ly0 = max(0, x0 - rect[0]), max(0, y0 - rect[1])
            lx1, ly1 = min(w, x1 - rect[0]), min(h, y1 - rect[1])
            if lx1 - lx0 >= 2 and ly1 - ly0 >= 2:
                sub = arr[ly0:ly1, lx0:lx1]
                return Image.fromarray(np.ascontiguousarray(sub[:, :, ::-1]))
    return ImageGrab.grab(bbox=bbox, all_screens=False)


def analyze_hud(pil):
    """Parse the reeling HUD. Returns a dict, or None when the reel track is not on screen.

    The HUD shifts with the camera and scales with zoom, so the detector first locates the
    reel TRACK (the two near-white border lines of its rounded rectangle) and then looks for
    the teal zone, the fish icon and the progress meter only inside / next to that track.
    Every size test is relative to the track (gap between the border lines, track height),
    so the small classic HUD and the big close-up HUD of the inward zoom mode both work.
    Several white column pairs are tried (the rod gauge pole can sit close to the track and
    scene highlights can pollute a column): the first pair that yields a valid zone wins.
    """
    im = np.asarray(pil).astype(np.int16)
    R, G, B = im[:, :, 0], im[:, :, 1], im[:, :, 2]
    x0, y0 = HUD_BBOX[0], HUD_BBOX[1]

    # --- 1) candidate border lines: columns with many near-white pixels
    white = (R > 202) & (G > 202) & (B > 202)
    wsub = white[:, :]
    colcnt = wsub.sum(axis=0)
    cand = np.where(colcnt >= 80)[0]
    groups = []
    for c in cand:
        c = int(c)
        if groups and c - groups[-1][-1] <= 2:
            groups[-1].append(c)
        else:
            groups.append([c])
    centers = [int(round(float(np.mean(g)))) for g in groups]

    def _white_span(col_mask, max_gap=260):
        """(first, last) row of the biggest cluster of white pixels in a column, bridging gaps.
        The track border is a striped ornament in the outward view (white runs of ~20 px with
        4-5 px gaps) and the teal zone is drawn across the border lines there (gaps up to ~90
        px), so a contiguous run is too strict; the gap limit still keeps unrelated white UI far
        above / below the track (bottom bar, prompts, ...) out of the extent."""
        ys = np.where(col_mask)[0]
        if len(ys) == 0:
            return None
        best = None
        s = p = int(ys[0])
        for y in ys[1:]:
            y = int(y)
            if y - p <= max_gap:
                p = y
            else:
                if best is None or p - s > best[1] - best[0]:
                    best = (s, p)
                s = p = y
        if best is None or p - s > best[1] - best[0]:
            best = (s, p)
        return best

    # During the "tall" catch animation the zone is drawn over the border lines and hides
    # them, so the border's vertical span may be interrupted by teal as well as by its own
    # striped ornament -> count zone-teal pixels as bridge evidence when tracing a column.
    teal_all = (G > 100) & (G - R > 22) & (G - R < 85) & (B > G - 45) & (B <= G + 8) & (G < 200)
    line_ev = wsub | teal_all
    ext = {}
    for c in centers:
        span = _white_span(line_ev[:, max(0, c - 1):c + 2].any(axis=1))
        ext[c] = span if span is not None and span[1] - span[0] + 1 >= 60 else None

    pairs = []
    for i in range(len(centers)):
        for j in range(i + 1, len(centers)):
            L, Rr = centers[i], centers[j]
            gap = Rr - L
            # outward view: gap ~40-55 px; inward close-up view: gap ~55-115 px
            if not (32 <= gap <= 140) or ext[L] is None or ext[Rr] is None:
                continue
            lo = max(ext[L][0], ext[Rr][0])
            hi = min(ext[L][1], ext[Rr][1])
            if hi - lo < 110:
                continue
            pairs.append((gap, L, Rr, lo, hi))
    pairs.sort()                                    # smallest gap first (most likely the track)
    for gap, L, Rr, t_top, t_bot in pairs:
        out = _analyze_track(im, R, G, B, gap, L, Rr, t_top, t_bot)
        if out is None:
            continue
        # convert crop-local coordinates to absolute screen coordinates
        out["zt"] += y0
        out["zb"] += y0
        out["zl"] += x0
        out["zr"] += x0
        out["zc"] = (out["zt"] + out["zb"]) / 2.0
        if out["fish"] > 0:
            out["fish"] += y0
        out["track"] = (out["track"][0] + x0, out["track"][1] + y0,
                        out["track"][2] + x0, out["track"][3] + y0)
        return out
    return None


def _analyze_track(im, R, G, B, gap, L, Rr, t_top, t_bot):
    """Teal zone + fish icon + progress meter for ONE candidate track pair (crop-local
    coordinates). Returns the HUD dict (crop-local) or None when there is no valid zone."""
    track_h = t_bot - t_top
    ix0, ix1 = L + 3, Rr - 2
    width = ix1 - ix0
    if width < 20:
        return None

    # --- 2) teal zone, restricted to the track interior
    teal = (G > 100) & (G - R > 22) & (G - R < 85) & (B > G - 45) & (B <= G + 8) & (G < 200)
    sub = teal[t_top:t_bot + 1, ix0:ix1]
    need = max(10, int(width * 0.40))            # narrow boxes (rare fish) still count
    bridge = max(40, int(width * 0.75))          # gap the fish icon may cut into a zone row
    row_len = np.zeros(sub.shape[0], dtype=np.int16)
    row_lo = np.zeros(sub.shape[0], dtype=np.int16)
    row_hi = np.zeros(sub.shape[0], dtype=np.int16)
    for r in range(sub.shape[0]):
        row = sub[r]
        if not row.any():
            continue
        d = np.diff(np.concatenate(([0], row.astype(np.int8), [0])))
        starts = np.where(d == 1)[0]
        ends = np.where(d == -1)[0] - 1
        if len(starts) == 0:
            continue
        # bridge the gap where the fish icon sits inside the zone
        best_len, best_lo, best_hi = 0, 0, 0
        cur_lo, cur_hi = int(starts[0]), int(ends[0])
        for st_, en_ in zip(starts[1:], ends[1:]):
            if int(st_) - cur_hi - 1 <= bridge:
                cur_hi = int(en_)
            else:
                if cur_hi - cur_lo + 1 > best_len:
                    best_len, best_lo, best_hi = cur_hi - cur_lo + 1, cur_lo, cur_hi
                cur_lo, cur_hi = int(st_), int(en_)
        if cur_hi - cur_lo + 1 > best_len:
            best_len, best_lo, best_hi = cur_hi - cur_lo + 1, cur_lo, cur_hi
        row_len[r] = best_len
        row_lo[r] = best_lo
        row_hi[r] = best_hi
    zrows = np.where(row_len >= need)[0]
    if len(zrows) < 6:
        return None
    blocks = []
    s = p = int(zrows[0])
    for r in zrows[1:]:
        r = int(r)
        if r - p <= 2:
            p = r
        else:
            blocks.append((s, p))
            s = p = r
    blocks.append((s, p))
    ra, rb = max(blocks, key=lambda b: b[1] - b[0])
    min_zh = max(8, int(0.06 * track_h))         # the rarest fish have a much shorter box
    if rb - ra + 1 < min_zh:
        return None
    zt, zb = ra + t_top, rb + t_top
    seg = row_len[ra:rb + 1] > 0
    zl = int(np.median(row_lo[ra:rb + 1][seg])) + ix0
    zr = int(np.median(row_hi[ra:rb + 1][seg])) + ix0
    zh = zb - zt
    zw = zr - zl
    # scale-relative sanity checks: the zone is a vertical rectangle inside the track.
    # (outward view: zh/track_h ~0.29-0.41, zw/gap ~0.5-0.72; close-up: ~0.2-0.3, ~0.7-0.8;
    #  rare fish have smaller boxes, down to ~10 % of the track height)
    if not (min_zh <= zh <= 1.02 * track_h and 0.18 * gap <= zw <= gap):
        return None

    # "tall" = the catch animation where the zone swells: absolute 125 px in the outward
    # view (track_h <= ~310), 40 % of the track height in the close-up view (zone ~100 px
    # is normal there, so 125 px would fire all the time)
    tall = zh >= max(125.0, 0.40 * track_h)
    out = {"zt": zt, "zb": zb, "zl": zl, "zr": zr, "zc": (zt + zb) / 2.0, "zh": zh,
           "tall": tall, "fish": -1, "fish_px": 0, "prog": None,
           "track": (L, t_top, Rr, t_bot)}

    # --- 3) fish icon: largest goldfish (warm) / blue / red / green blob inside the track
    fsub = im[t_top:t_bot + 1, ix0:ix1]
    r_, g_, b_ = fsub[:, :, 0], fsub[:, :, 1], fsub[:, :, 2]
    warm = (r_ > 140) & (r_ - b_ > 45) & (g_ > 100)          # goldfish / orange
    red = (r_ > 140) & (r_ - g_ > 55) & (r_ - b_ > 55)       # red fish
    green = (g_ > 110) & (g_ - r_ > 30) & (g_ - b_ > 50)     # green fish (not teal: B far below G)
    blue = (b_ > 180) & (g_ > 170) & (b_ - r_ > 40)          # blue / cyan fish
    fmask = (warm | red | green | blue).astype(np.uint8)
    n, _lab, stats, cent = cv2.connectedComponentsWithStats(fmask, connectivity=8)
    # icon size limits relative to the track interior, so the same detector serves both
    # zoom levels (and the smaller icons of rare fish)
    area_lo = max(20, int(0.003 * width * track_h))
    area_hi = int(0.18 * width * track_h)
    fw_min = max(8, int(0.10 * width))
    fh_min = max(5, int(0.05 * width))
    bestf = None
    for i in range(1, n):
        fx, fy, fw, fh, area = stats[i]
        if area_lo <= area <= area_hi and fw >= fw_min and fh >= fh_min:
            if bestf is None or area > bestf[0]:
                bestf = (int(area), float(cent[i][1]) + t_top, int(fx) + ix0, int(fw), int(fh))
    if bestf is not None:
        out["fish"] = int(round(bestf[1]))
        out["fish_px"] = bestf[0]

    # --- 4) progress meter: contiguous cyan fill left of the track, growing upward.
    # In the close-up view the meter sits further left (~1 track gap), in the outward view
    # it is within ~40 px of the track, so the window scales with the gap.
    pc0, pc1 = max(0, L - max(72, int(gap * 1.15))), max(1, L - 8)
    if pc1 - pc0 >= 4:
        csub = im[:, pc0:pc1]
        cr, cg, cb2 = csub[:, :, 0], csub[:, :, 1], csub[:, :, 2]
        cyan = (cg > 160) & (cb2 > 180) & (cb2 - cg > 5) & (cr < 170)
        cyan[:t_top, :] = False
        cyan[t_bot + 1:, :] = False
        prows = np.where(cyan.sum(axis=1) >= 2)[0]
        if len(prows):
            rs = set(int(v) for v in prows)
            bot = max(rs)
            top = bot
            while (top - 1) in rs or (top - 2) in rs:
                top -= 1 if (top - 1) in rs else 2
            out["prog"] = (bot - top) / (0.72 * max(1, t_bot - t_top))
    return out


def _bang_sub(ctx_arr, close=False):
    """Crop the "!" search box (outward or close-up) out of the CTX array, plus its screen rect."""
    rect = BANG_RECT_CLOSE if close else BANG_RECT_FAR
    sx0, sy0 = rect[0] - CTX_BBOX[0], rect[1] - CTX_BBOX[1]
    sx1, sy1 = rect[2] - CTX_BBOX[0], rect[3] - CTX_BBOX[1]
    return ctx_arr[sy0:sy1, sx0:sx1], rect


def red_pixels(ctx_arr, close=False):
    """Total bright-red pixel count inside the "!" search box (diagnostics only)."""
    sub, _rect = _bang_sub(ctx_arr, close)
    R, G, B = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    red = (R > 200) & (G < 110) & (B < 110) & (R - G > 120)
    return int(red.sum())


def bang_detected(ctx_arr, close=False):
    """Detect the red "!" bite marker above the character's head.

    The marker is a tall bright-red bar with a dot under it. In the outward view it is a
    small component (~30x58 px); in the inward close-up view it is huge (~60x285 px, the
    bar can even reach the top of the screen), so the search box and the size limits
    depend on the zoom mode. Returns (found, pixels, info).
    """
    sub, rect = _bang_sub(ctx_arr, close)
    if close:
        min_area, min_w, min_h, aspect = (BANG_CLOSE_MIN_AREA, BANG_CLOSE_MIN_W,
                                          BANG_CLOSE_MIN_H, BANG_CLOSE_ASPECT)
    else:
        min_area, min_w, min_h, aspect = BANG_MIN_AREA, BANG_MIN_W, BANG_MIN_H, BANG_ASPECT
    R, G, B = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    mask = ((R > 200) & (G < 110) & (B < 110) & (R - G > 120)).astype(np.uint8)
    px = int(mask.sum())
    if px < 600:
        return False, px, None
    n, _lab, stats, _cent = cv2.connectedComponentsWithStats(mask, connectivity=8)
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if (area >= min_area and w >= min_w and h >= min_h
                and aspect[0] <= (h / max(1, w)) <= aspect[1]):
            info = (int(area), int(w), int(h), int(x) + rect[0], int(y) + rect[1])
            return True, px, info
    return False, px, None


# ----------------------------------------------------------------------------
# "Find the pond" search + unattended-safety tuning
# ----------------------------------------------------------------------------
IDLE_SEARCH_AFTER = 5.0          # s without the cast prompt in IDLE before searching
# Search recipe: zoom out to the maximum distance, tilt the camera to a top-down view,
# locate the pond as the largest dark-blue water blob, steer/walk to it until the
# "E Lake ..." prompt appears, then restore the camera.
SEARCH_ZOOM_OUT_TAPS = 12        # O key taps -> zoom out to the maximum distance
SEARCH_ZOOM_IN_TAPS = 4          # I key taps after arriving -> a far-medium view (prompt visible,
                                 # cast + '!' detection verified). Zooming in further at the bank
                                 # pushes the camera into snow banks / candy canes.
# --- camera zoom modes (Settings -> "Close-up zoom mode (inward)" / tuning.zoom_mode) ----------
#   outward (default): zoom fully OUT to the max clamp (O), then a few I taps back in -> the classic
#                      far view: small reel HUD, less accurate but wide field of view.
#   inward  (close-up): zoom fully IN to the min clamp (I), then a few O taps back out -> the camera
#                      stays close: the reel HUD is ~2.5x bigger, so zone / fish / bite detection is
#                      much more accurate (and the prompt shows "E Lake Fish" instead of "Cast").
ZOOM_MODE_OUTWARD = "outward"
ZOOM_MODE_INWARD = "inward"
INWARD_ZOOM_IN_TAPS = 24         # I taps -> park the camera at the closest zoom clamp
INWARD_BACKOFF_TAPS = 3          # O taps back out from the clamp (tunable: inward_backoff_taps).
                                 # 3 taps keeps the whole "!" marker and the reel HUD comfortably
                                 # on screen; 0-1 is so close that the "!" gets cut off at the top.
SEARCH_TILT_CLAMP = 2000         # mouse pixels down -> parks the camera at the down pitch clamp
SEARCH_TILT_BACK = 200           # mouse pixels up from the clamp -> steep top-down view (~-75 deg)
SEARCH_LEVEL_UP = 990            # mouse pixels up from the search view -> roughly level again
SEARCH_TURN_PX = 175             # camera yaw step while scanning (~22 degrees)
SEARCH_TURN_STEPS_FULL = 16      # such steps for one full circle
SEARCH_STEP_GAP = 0.15           # s between search ticks
SEARCH_WALK_LEG = 0.45           # s of W per approach step (pond already large in view)
SEARCH_WALK_LEG_LONG = 0.75      # s of W per approach step (pond still far)
SEARCH_WALK_BLIND = 0.90         # s of W when nothing is in view after a full turn
SEARCH_POND_MIN_AREA = 6000      # px: smallest blob accepted as the pond
SEARCH_POND_CLOSE_AREA = 260000  # px: blob this large = right at / on the pond
SEARCH_MAX_TIME = 60.0           # s of searching before counting it as tamper
MAX_RELOGS_WITHOUT_CATCH = 4     # stop and alert instead of rejoining forever
SAFE_CURSOR = (860, 420)         # harmless spot in the 3D view for injected clicks
RELOG_GRACE = RELOG_LOAD_WAIT + 15.0   # s to wait for Roblox to load before searching


def find_pond(pil):
    """Locate the fishing pond in a full frame: the largest dark-blue water blob.

    Water is distinctly bluer than snow, ice and roads (B - R > 20, B - G > 8) and
    darker than the ice floes. Works in day, dusk and night while looking down from
    above. Returns (area, cx, cy, x0, y0, x1, y1) or None.
    """
    im = np.asarray(pil).astype(np.int16)
    R, G, B = im[:, :, 0], im[:, :, 1], im[:, :, 2]
    water = (B - R > 20) & (B - G > 8) & (G > 32) & (R < 130) & (B < 190)
    water[:80, :] = False            # top bar
    water[990:, :] = False           # bottom hotbar strip
    m = cv2.morphologyEx(water.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((21, 21), np.uint8))
    n, _lab, stats, cent = cv2.connectedComponentsWithStats(m, connectivity=8)
    best = None
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area >= SEARCH_POND_MIN_AREA and h >= 60 and w >= 80:
            if best is None or area > best[0]:
                best = (int(area), float(cent[i][0]), float(cent[i][1]),
                        int(x), int(y), int(x + w), int(y + h))
    return best


class Bot:
    def __init__(self, args):
        self.args = args
        # Background input: post keys/clicks straight to the Roblox window (PostMessage)
        # instead of global SendInput. The bot then never needs Roblox in the foreground
        # and never touches the real mouse/keyboard, so you can keep using the PC.
        self.background = bool(getattr(args, "background", False)) and not self.args.monitor
        self.inp = Input(backend="background" if self.background else "sendinput")
        self._warned_look = False
        self.base_dir = BASE_DIR
        self.log_dir = os.path.join(self.base_dir, "logs")
        os.makedirs(self.log_dir, exist_ok=True)
        self.event_file = os.path.join(self.log_dir, "events.log")
        tpl_gray = cv2.imdecode(np.frombuffer(base64.b64decode(TPL_B64), dtype=np.uint8),
                                cv2.IMREAD_GRAYSCALE)
        self.tpl = {}
        for sc in PROMPT_SCALES:
            self.tpl[sc] = cv2.resize(tpl_gray, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
        self.tpl_present = cv2.imdecode(np.frombuffer(base64.b64decode(OPEN_PRESENT_B64), dtype=np.uint8),
                                        cv2.IMREAD_GRAYSCALE)
        self.tpl_lake = cv2.imdecode(np.frombuffer(base64.b64decode(TPL_LAKE_B64), dtype=np.uint8),
                                     cv2.IMREAD_GRAYSCALE)
        self.reel_count = 0
        self.catch_count = 0
        self.present_count = 0
        self.rare_count = 0             # catches with a small box (box_h / track_h <= rare_box_ratio)

        # ---- optional JSON config + CLI overrides (webhook / private server / relog rules)
        cfg = {}
        if os.path.isfile(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    cfg = json.load(f) or {}
            except Exception as exc:  # noqa: BLE001
                print("config file error:", exc)
        webhook_url = args.webhook if args.webhook is not None else cfg.get("webhook_url", "")
        self.webhook = Webhook(webhook_url)
        link = args.private_link if args.private_link is not None else cfg.get("private_server_link", "")
        self.private_uri = build_roblox_uri(link, PLACE_ID)
        self.public_uri = f"roblox://experiences/start?placeId={PLACE_ID}"
        self.relog_after = (args.relog_after if args.relog_after is not None
                            else int(cfg.get("relog_after_tampers", RELOG_AFTER_TAMPERS)))
        self.private_after = (args.private_after if args.private_after is not None
                              else int(cfg.get("private_after_relogs", PRIVATE_AFTER_RELOGS)))
        # ---- tunable settings (Settings page -> config "tuning"; defaults = module constants)
        tun = cfg.get("tuning") if isinstance(cfg.get("tuning"), dict) else {}
        self.cast_hold = cfg_number(tun, "cast_hold_s", CAST_HOLD, 0.2, 3.0)
        self.after_catch_w = cfg_number(tun, "after_catch_w_s", AFTER_CATCH_W, 0.0, 1.0)
        self.after_w_steps = (self.after_catch_w,) + AFTER_W_STEPS_REST
        self.wait_bite_timeout = cfg_number(tun, "wait_bite_timeout_s", WAIT_BITE_TIMEOUT, 3.0, 120.0)
        self.after_timeout = cfg_number(tun, "after_timeout_s", AFTER_TIMEOUT, 2.0, 60.0)
        self.stuck_recover_time = cfg_number(tun, "stuck_recover_time_s", STUCK_RECOVER_TIME, 3.0, 120.0)
        self.lookahead = cfg_number(tun, "reel_lookahead_s", LOOKAHEAD, 0.0, 1.0)
        self.deadband = cfg_number(tun, "reel_deadband_px", DEADBAND, 0.25, 20.0)
        # zoom mode: "outward" (classic far view) or "inward" (close-up view, big HUD)
        zm = str(tun.get("zoom_mode", ZOOM_MODE_OUTWARD) or "").strip().lower()
        self.zoom_mode = (ZOOM_MODE_INWARD if zm in ("inward", "in", "close", "closeup", "close-up")
                          else ZOOM_MODE_OUTWARD)
        self.zoom_in = self.zoom_mode == ZOOM_MODE_INWARD
        self.inward_backoff_taps = int(cfg_number(tun, "inward_backoff_taps", INWARD_BACKOFF_TAPS, 0, 12))
        self.rare_box_ratio = cfg_number(tun, "rare_box_ratio", RARE_BOX_RATIO, 0.05, 0.60)
        self.tamper_count = 0
        self.tampers_since_catch = 0
        self.relog_count = 0
        self.catches_at_last_relog = 0
        self.just_relogged = False
        self.ui_state = None        # optional dict shared with the GUI for live status
        # In background mode the bot never touches the real mouse/keyboard, so there is
        # nothing to step aside for (and no focus to guard).
        self.yield_to_user = (bool(getattr(args, "yield_to_user", True)) and not self.args.monitor
                              and not self.background)
        if self.yield_to_user:
            USER_INPUT.start()

    # ------------------------------------------------------------------ logging
    def log(self, msg):
        line = time.strftime("%H:%M:%S") + "  " + msg
        try:
            print(line, flush=True)
        except Exception:  # noqa: BLE001
            pass
        try:
            with open(self.event_file, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d ") + line + "\n")
        except OSError:
            pass

    def wsend(self, text):
        """Send a Discord webhook message (non-blocking, ignored if not configured)."""
        self.webhook.send(text)

    def save_screenshot(self, tag):
        try:
            p = os.path.join(self.log_dir, f"{tag}_{time.strftime('%H%M%S')}.png")
            ImageGrab.grab(all_screens=False).save(p)
            self.log(f"saved screenshot {p}")
        except Exception as exc:  # noqa: BLE001
            self.log(f"screenshot failed: {exc}")

    # ------------------------------------------------------------------ vision
    def lake_word_score(self, gray, center, sc):
        """Score for the word 'Lake' to the right of the E badge (prompt text check)."""
        cx, cy = center
        gx0, gy0 = CTX_BBOX[0], CTX_BBOX[1]
        best = 0.0
        for s in (sc - 0.1, sc, sc + 0.1):
            if not (0.55 <= s <= 2.5):
                continue
            x0 = max(0, int(cx + 30 * s) - gx0)
            x1 = min(gray.shape[1], int(cx + 72 * s) + 1 - gx0)
            y0 = max(0, int(cy - 22 * s) - gy0)
            y1 = min(gray.shape[0], int(cy + 6 * s) + 1 - gy0)
            region = gray[y0:y1, x0:x1]
            t = cv2.resize(self.tpl_lake, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            if region.shape[0] < t.shape[0] or region.shape[1] < t.shape[1]:
                continue
            res = cv2.matchTemplate(region, t, cv2.TM_CCOEFF_NORMED)
            best = max(best, float(res.max()))
        return best

    def find_prompt(self, ctx_arr):
        """Returns (badge_score, badge_center, scale, lake_word_score)."""
        gray = cv2.cvtColor(ctx_arr.astype(np.uint8), cv2.COLOR_RGB2GRAY)
        best = (0.0, None, None)
        for sc, t in self.tpl.items():
            if t.shape[0] >= gray.shape[0] or t.shape[1] >= gray.shape[1]:
                continue
            res = cv2.matchTemplate(gray, t, cv2.TM_CCOEFF_NORMED)
            _, mx, _, loc = cv2.minMaxLoc(res)
            if mx > best[0]:
                best = (float(mx), (loc[0] + CTX_BBOX[0] + t.shape[1] // 2,
                                    loc[1] + CTX_BBOX[1] + t.shape[0] // 2), sc)
        score, loc, sc = best
        lake = self.lake_word_score(gray, loc, sc) if (loc is not None and score >= PROMPT_MIN_SCORE) else 0.0
        return score, loc, sc, lake

    def grab_ctx(self):
        return np.asarray(grab(CTX_BBOX)).astype(np.int16)

    def find_portal(self, full_img=None):
        """Locate the bright white RACE portal - the landmark right next to the fishing
        pond. Returns (area, cx, cy) for the largest bright blob, or None."""
        if full_img is None:
            full_img = ImageGrab.grab(all_screens=False)
        im = np.asarray(full_img).astype(np.int16)
        sub = im[90:600, 100:1820]
        R, G, B = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
        mask = ((R > 225) & (G > 225) & (B > 225)).astype(np.uint8)
        n, _lab, stats, cent = cv2.connectedComponentsWithStats(mask, connectivity=8)
        best = None
        for i in range(1, n):
            x, y, w, h, area = stats[i]
            if area >= 2500 and h >= 40 and w >= 30:
                if best is None or area > best[0]:
                    best = (int(area), int(cent[i][0]) + 100, int(cent[i][1]) + 90)
        return best

    def present_score(self):
        """Score for the 'OPEN PRESENT' button at the bottom-centre of the screen."""
        img = np.asarray(grab(PRESENT_REGION))
        gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
        res = cv2.matchTemplate(gray, self.tpl_present, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        return float(mx), (loc[0] + PRESENT_REGION[0], loc[1] + PRESENT_REGION[1])

    # ------------------------------------------------------------------ actions
    def sleep(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if stop_requested():
                break
            time.sleep(min(0.01, max(0.0, end - time.time())))

    def _move_abs(self, px, py):
        """Move the pointer to screen (px, py): real cursor (SendInput) or the window's
        virtual pointer via a posted WM_MOUSEMOVE (background mode)."""
        if self.background:
            self.inp.mouse_move_screen(px, py)
            return
        sw = max(1, USER32.GetSystemMetrics(0) - 1)
        sh = max(1, USER32.GetSystemMetrics(1) - 1)
        inp = INPUT(type=0)
        inp.u.mi = MOUSEINPUT(int(px * 65535 / sw), int(py * 65535 / sh), 0, 0x0001 | 0x8000, 0, 0)
        _send_input(inp)

    def safe_cursor(self):
        """Put the cursor on a harmless spot in the 3D view (not over any UI)."""
        if self.args.monitor:
            return
        self._move_abs(*SAFE_CURSOR)
        time.sleep(0.03)
        self._move_abs(*SAFE_CURSOR)

    def look_rel(self, dx=0, dy=0, hold_rmb=False):
        """Rotate the camera by (dx, dy) mouse pixels using RMB + relative moves.

        The cursor is re-centred to the middle of the screen before every chunk so a
        large turn can never be clipped by a screen edge (which used to leave the
        camera pitch/zoom out of sync after the pond search).
        """
        if self.args.monitor:
            return
        if self.background:
            # Relative mouse look is raw input (and RMB would make Roblox capture the
            # real cursor) - not possible with posted window messages.
            if not self._warned_look:
                self._warned_look = True
                self.log("background input cannot rotate the camera (mouse look needs raw input) "
                         "-> camera turns are skipped")
            return
        rem_x, rem_y = int(dx), int(dy)
        first = True
        while abs(rem_x) > 0 or abs(rem_y) > 0 or first:
            sx = max(-420, min(420, rem_x))
            sy = max(-280, min(280, rem_y))
            USER32.SetCursorPos(960, 540)
            self.sleep(0.03)
            if not self.inp.rmb:
                self.inp.rmb_down()
                self.sleep(0.05)
            self.inp.mouse_move_rel(sx, sy)
            self.sleep(0.04)
            rem_x -= sx
            rem_y -= sy
            first = False
        if not hold_rmb:
            self.inp.rmb_up()
            self.sleep(0.03)

    def click_at(self, x, y):
        """Move the cursor to (x, y), left-click, then move it back."""
        if self.background:
            # Posted mouse messages carry client coordinates; the real cursor never moves.
            self.inp.mouse_move_screen(x, y)
            time.sleep(0.08)
            self.inp.lmb_down()
            self.sleep(0.06)
            self.inp.lmb_up()
            time.sleep(0.05)
            self.inp.mouse_move_screen(*SAFE_CURSOR)
            return
        pt = POINT()
        USER32.GetCursorPos(ctypes.byref(pt))
        self._move_abs(x, y)
        time.sleep(0.08)
        self._move_abs(x, y)
        time.sleep(0.06)
        self.inp.lmb_down()
        self.sleep(0.06)
        self.inp.lmb_up()
        time.sleep(0.05)
        self._move_abs(pt.x, pt.y)

    def open_present_if_visible(self, score, loc):
        """Click OPEN PRESENT until the button is gone (handles several stacked presents)."""
        clicks = 0
        while clicks < PRESENT_MAX_CLICKS and not stop_requested():
            if score is None:
                score, loc = self.present_score()
            if score < PRESENT_MIN_SCORE:
                break
            clicks += 1
            self.present_count += 1
            self.log(f"OPEN PRESENT button detected (score {score:.2f}, at {loc}) -> "
                     f"clicking {PRESENT_CLICK} (present #{self.present_count})")
            self.wsend(f"[present] OPEN PRESENT detected -> clicked it (present #{self.present_count}).")
            if self.args.monitor:
                break
            self.click_at(*PRESENT_CLICK)
            self.sleep(PRESENT_CLICK_GAP)
            score = None
        return clicks > 0

    def hold_key(self, vk, seconds):
        self.inp.key_down(vk)
        try:
            self.sleep(seconds)
        finally:
            self.inp.key_up(vk)

    def tap_key(self, vk, hold=0.05, gap=0.06):
        """One short key tap (used for the camera zoom taps)."""
        self.inp.key_down(vk)
        self.sleep(hold)
        self.inp.key_up(vk)
        self.sleep(gap)

    def apply_zoom_mode(self):
        """Drive the camera zoom to this mode's working distance (also used after a pond search).

        outward - zoom fully out to the max clamp (O), then a few I taps in: far view, small
                  HUD, wider field of view but less accurate detection.
        inward  - zoom fully in to the min clamp (I), then a few O taps back out: close-up view,
                  the reel HUD / prompt / "!" are much bigger and detection is a lot better.
        """
        if self.zoom_in:
            self.log(f"zoom preset: INWARD close-up (I x{INWARD_ZOOM_IN_TAPS} -> O x{self.inward_backoff_taps})")
            for _ in range(INWARD_ZOOM_IN_TAPS):
                self.tap_key(VK_I)
            for _ in range(self.inward_backoff_taps):
                self.tap_key(VK_O)
        else:
            self.log(f"zoom preset: OUTWARD (O x{SEARCH_ZOOM_OUT_TAPS} -> I x{SEARCH_ZOOM_IN_TAPS})")
            for _ in range(SEARCH_ZOOM_OUT_TAPS):
                self.tap_key(VK_O)
            for _ in range(SEARCH_ZOOM_IN_TAPS):
                self.tap_key(VK_I)
        self.sleep(0.3)

    def cast_and_confirm(self):
        """Hold E to cast, then verify the cast actually started: the "E ... Lake Cast"
        prompt has to disappear. If it is still there after the hold, the game did not
        pick up the key press (prompt flicker, lost focus, ...) -> hold E again instead
        of sitting in WAIT_BITE with no line in the water. Returns True when confirmed."""
        for attempt in range(1, CAST_RETRIES + 1):
            self.hold_key(VK_E, self.cast_hold)
            self.sleep(CAST_CONFIRM_DELAY)
            if stop_requested():
                return True
            score, _loc, _sc, lake = self.find_prompt(self.grab_ctx())
            prompt_still = score >= PROMPT_MIN_SCORE and lake >= LAKE_WORD_MIN_SCORE
            if not prompt_still:
                if attempt > 1:
                    self.log(f"cast confirmed on attempt {attempt} (prompt gone: badge {score:.2f}, "
                             f"lake {lake:.2f})")
                return True
            self.log(f"E hold attempt {attempt}/{CAST_RETRIES} did not start the cast "
                     f"(prompt still visible: badge {score:.2f}, lake {lake:.2f})")
            self.sleep(0.20)
        self.log("WARNING: cast could not be confirmed (prompt still visible after "
                 f"{CAST_RETRIES} E holds) - waiting for a bite anyway; check that Roblox keeps "
                 "focus, the character is at the lake and no key is stuck")
        return False

    def hook_click(self):
        self.inp.lmb_down()
        self.sleep(HOOK_HOLD)
        self.inp.lmb_up()

    # ------------------------------------------------------------------ tamper / relog
    def register_tamper(self, reason):
        """Count a tampering/interruption event. Returns True when it is time to rejoin."""
        self.tamper_count += 1
        self.tampers_since_catch += 1
        self.log(f"TAMPER #{self.tamper_count} ({reason}) - since last catch: "
                 f"{self.tampers_since_catch}/{self.relog_after}")
        self.wsend(f"[tamper] {reason}. Count since last catch: {self.tampers_since_catch}/{self.relog_after} "
                   f"(total {self.tamper_count}, catches {self.catch_count}).")
        return self.tampers_since_catch >= self.relog_after

    def do_relog(self):
        """Rejoin the game (or the private server after repeated tampering)."""
        # never rejoin forever without a catch in between
        if self.relog_count > 0 and self.catch_count == self.catches_at_last_relog \
                and self.relog_count >= MAX_RELOGS_WITHOUT_CATCH:
            self.log(f"giving up after {self.relog_count} rejoins without a single catch")
            self.wsend(f"[stop] Stopped: {self.relog_count} rejoins in a row without a catch. "
                       f"Manual help needed.")
            return False
        self.relog_count += 1
        self.catches_at_last_relog = self.catch_count
        use_private = bool(self.private_uri) and self.relog_count >= self.private_after
        uri = self.private_uri if use_private else self.public_uri
        kind = "PRIVATE SERVER" if use_private else "the game (public server)"
        self.log(f"RELGO #{self.relog_count}: rejoining {kind} -> {uri}")
        self.wsend(f"[relog] Rejoining {kind} (relog #{self.relog_count}) after repeated tampering.")
        self.inp.release_all()
        if not launch_uri(uri):
            self.log("failed to launch the Roblox URI")
            self.wsend("[relog] FAILED to launch the Roblox URI.")
            return False
        self.log(f"waiting {RELOG_LOAD_WAIT:.0f}s for Roblox to load...")
        self.sleep(RELOG_LOAD_WAIT)
        end = time.time() + 90
        while time.time() < end and not stop_requested():
            hwnd = find_roblox_window()
            if hwnd and (self.background or refocus_roblox(hwnd)):
                break
            time.sleep(0.3)
        self.tampers_since_catch = 0
        self.just_relogged = True
        return True

    # ------------------------------------------------------------------ top-level run loop
    def run(self):
        try:
            # keep the display and the system awake while the bot is running
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001 | 0x00000040)
        except Exception:  # noqa: BLE001
            pass
        if self.args.monitor:
            mode = "MONITOR (no input)"
        elif self.background:
            mode = "LIVE, background input (PostMessage - you keep mouse & keyboard)"
        else:
            mode = "LIVE"
        self.log(f"bot starting: {mode} | relog_after={self.relog_after} private_after={self.private_after} "
                 f"private_link={'yes' if self.private_uri else 'no'} "
                 f"webhook={'on' if self.webhook.enabled else 'off'}")
        self.wsend(f"[start] TSB Auto Fisher started ({mode}). relog_after={self.relog_after}, "
                   f"private_after={self.private_after}, private_link={'yes' if self.private_uri else 'no'}.")
        rc = 0
        try:
            while not stop_requested():
                result = self.run_session()
                if result is None:
                    break
                if self.args.monitor or self.args.no_relog:
                    self.log("relog requested but disabled -> stopping")
                    break
                if not self.do_relog():
                    rc = 1
                    break
        except KeyboardInterrupt:
            self.log("interrupted")
        finally:
            self.inp.release_all()
            try:
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            except Exception:  # noqa: BLE001
                pass
            summary = (f"catches={self.catch_count} presents={self.present_count} "
                       f"tampers={self.tamper_count} relogs={self.relog_count}")
            self.log("bot stopped: " + summary)
            self.wsend(f"[stop] TSB Auto Fisher stopped. {summary}")
            time.sleep(0.3)
        return rc

    def debug_shot(self, tag):
        if not DEBUG_SHOTS:
            return
        try:
            p = os.path.join(self.log_dir, f"debug_{tag}_{time.strftime('%H%M%S')}.jpg")
            ImageGrab.grab(all_screens=False).save(p, quality=85)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ one fishing session
    def run_session(self):
        hwnd = find_roblox_window()
        if not hwnd:
            self.log("Roblox window not found - waiting for it to appear...")
            self.wsend("[warn] Roblox window not found; waiting for it to appear.")
            end = time.time() + 120
            while time.time() < end and not stop_requested():
                time.sleep(1.0)
                hwnd = find_roblox_window()
                if hwnd:
                    break
            if not hwnd:
                return None
        self.inp.set_target(hwnd)                    # background backend binds to this HWND
        mode = "MONITOR" if self.args.monitor else ("BACKGROUND (PostMessage)" if self.background else "LIVE")
        self.log(f"Roblox window: {hwnd}  mode={mode}")
        self.safe_cursor()
        if not self.args.monitor and not self.args.no_zoom_reset:
            # Normalise the camera zoom to this mode's working distance (Roblox's "I + O"
            # reset combo is not reliable, so the preset clamps at one end and taps back):
            #   outward -> fully out (O clamp) + a few I taps in   (classic far view)
            #   inward  -> fully in  (I clamp) + a few O taps out  (close-up view, big HUD)
            self.apply_zoom_mode()

        state = "IDLE"
        t_state = time.time()
        t_start = time.time()
        t_step = 0.0
        steps = 0
        hook_clicks = 0
        t_session_grace = time.time() + 1.0     # ignore the Start click itself
        user_paused = False
        last_frame_t = -1.0
        last_prompt_t = 0.0
        prompt = (0.0, None, None, 0.0)
        prompt_on = False
        last_present_t = 0.0
        present = (0.0, (0, 0))
        present_on = False
        prev_zc = None
        prev_fish = None
        vz = 0.0
        vf = 0.0
        t_prev = None
        hold = False
        last_fish = None
        reel_log = []
        box_ratios = []               # per-reel samples of zone height / track height ("box size")
        t_reel = 0.0
        none_streak = 0
        bar_streak = 0
        max_bang = 0
        warned_focus = False
        t_pause_start = 0.0
        t_stuck_shot = 0.0
        t_stuck_w = 0.0
        t_stuck_e = 0.0
        stuck_n = 0
        t_last_status = 0.0
        # "find the pond" search
        search_on = False
        search_phase = ""
        search_step = 0
        t_search = 0.0
        t_search_start = 0.0
        search_area = 0
        search_stuck_legs = 0
        prompt_scan_left = 0          # 45-degree look-around steps after the camera restore
        t_prompt_scan = 0.0

        def go(new_state):
            nonlocal state, t_state, last_prompt_t, last_present_t
            if new_state != state:
                self.log(f"state {state} -> {new_state}")
            state = new_state
            t_state = time.time()
            if new_state in ("IDLE", "AFTER", "STUCK"):
                last_prompt_t = 0.0
                last_present_t = 0.0

        def end_search(restore_camera=False):
            nonlocal search_on, search_step, search_phase
            if not search_on:
                return
            self.inp.rmb_up()
            search_on = False
            search_phase = ""
            search_step = 0
            if restore_camera and not self.args.monitor:
                # back up from the steep search view to roughly level, then restore the
                # working zoom of the active mode (outward: far view / inward: close-up)
                self.look_rel(0, -SEARCH_LEVEL_UP)
                self.apply_zoom_mode()
                self.sleep(0.35)
            self.safe_cursor()
            if self.ui_state is not None:
                self.ui_state["portal_pos"] = None

        def start_reel():
            """Enter REEL: reset the controller and open a fresh log."""
            nonlocal reel_log, box_ratios, prev_zc, prev_fish, vz, vf, t_prev, hold, last_fish
            nonlocal t_reel, none_streak, t_step, steps
            reel_log = []
            box_ratios = []
            prev_zc = prev_fish = None
            vz = vf = 0.0
            t_prev = None
            hold = False
            last_fish = None
            t_reel = time.time()
            none_streak = 0
            steps = 0
            t_step = 0.0
            self.debug_shot("reel")
            go("REEL")

        while True:
            now = time.time()
            if stop_requested():
                self.log("stop requested")
                return None
            if self.args.seconds and now - t_start > self.args.seconds:
                self.log("time limit reached")
                return None
            if self.args.max_catches and self.catch_count >= self.args.max_catches:
                self.log("max catches reached")
                return None

            # ---- step aside while the user is really using mouse / keyboard
            user_active = False
            if self.yield_to_user:
                u_t = USER_INPUT.last_input
                user_active = (u_t > t_session_grace) and (now - u_t < USER_IDLE_RESUME)
            if user_paused and not user_active:
                user_paused = False
                self.log("user idle again -> resuming")
                fg_now = USER32.GetForegroundWindow()
                if fg_now != hwnd and fg_now not in PAUSE_OK_HWNDS:
                    refocus_roblox(hwnd)
                last_prompt_t = 0.0
                if state in ("WAIT_BITE", "HOOK_WAIT"):
                    # The pause may have interrupted the cast. If the "E Lake Cast" prompt is
                    # back, nothing is in the water -> restart the cycle (recast) instead of
                    # waiting for a bite that can never come. Otherwise the line is still out:
                    # give the pending bite a fresh timeout.
                    p_score, _ploc, _psc, p_lake = self.find_prompt(self.grab_ctx())
                    if p_score >= PROMPT_MIN_SCORE and p_lake >= LAKE_WORD_MIN_SCORE:
                        self.log("cast prompt is back after the pause -> recasting")
                        go("IDLE")
                    else:
                        t_state = time.time()
            if user_active:
                if not user_paused:
                    user_paused = True
                    self.inp.release_all()
                    self.log(f"real user input detected -> paused (auto-resume after "
                             f"{USER_IDLE_RESUME:.0f}s without input)")
                    if state == "REEL":
                        go("AFTER")          # the reel is lost; recover at the bank after resuming
                if self.ui_state is not None:
                    self.ui_state.update({"state": state, "focused": False, "user_active": True,
                                          "catches": self.catch_count, "presents": self.present_count,
                                          "tampers": self.tamper_count, "relogs": self.relog_count})
                time.sleep(0.03)
                t_state += 0.03
                continue

            # ---- focus guard (foreground SendInput mode only: background input never
            #      needs Roblox in front, so the bot keeps fishing while you use the PC)
            if not self.background:
                fg = USER32.GetForegroundWindow()
                if fg != hwnd:
                    self.inp.release_all()
                    panel_front = fg in PAUSE_OK_HWNDS
                    if not warned_focus:
                        if panel_front:
                            self.log("paused: control panel is in the foreground (minimize it to resume)")
                        else:
                            self.log("Roblox is not the foreground window -> paused (will try to refocus)")
                        warned_focus = True
                        t_pause_start = now
                    elif (not panel_front and now - t_pause_start > PAUSE_REFOCUS_AFTER
                          and not (self.yield_to_user and USER_INPUT.last_input > t_session_grace
                                   and now - USER_INPUT.last_input < USER_IDLE_RESUME)):
                        t_pause_start = now
                        if refocus_roblox(hwnd):
                            self.log("brought the Roblox window back to the foreground")
                    if self.ui_state is not None:
                        self.ui_state.update({"state": state, "focused": False, "user_active": False,
                                              "catches": self.catch_count, "presents": self.present_count,
                                              "tampers": self.tamper_count, "relogs": self.relog_count})
                    time.sleep(0.08)
                    t_state += 0.08
                    continue
                if warned_focus:
                    self.log("Roblox focused again -> resuming")
                    warned_focus = False

            # ---- in REEL process every captured frame only once (the loop outruns the frame stream)
            if state == "REEL":
                fr = wgc_frame()
                if fr is not None:
                    if fr[1] == last_frame_t:
                        time.sleep(0.002)
                        continue
                    last_frame_t = fr[1]

            # ---- HUD (reeling bar)
            hud = analyze_hud(grab(HUD_BBOX))
            bar_streak = bar_streak + 1 if hud is not None else 0
            bar = bar_streak >= 2

            # ---- context (bite marker + prompt + present button), only outside of REEL
            bang = False
            bang_px = 0
            bang_info = None
            if state != "REEL":
                ctx_arr = self.grab_ctx()
                bang, bang_px, bang_info = bang_detected(ctx_arr, close=self.zoom_in)
                if state == "WAIT_BITE" and bang_px > max_bang:
                    max_bang = bang_px
                # the prompt / present templates are only needed when looking for
                # something to press (IDLE, AFTER, STUCK); while waiting for the bite
                # keep the loop fast so the "!" is caught the moment it appears.
                if state in ("IDLE", "AFTER", "STUCK"):
                    if now - last_prompt_t >= PROMPT_REEVAL:
                        prompt = self.find_prompt(ctx_arr)
                        prompt_on = (prompt[0] >= PROMPT_MIN_SCORE
                                     and prompt[3] >= LAKE_WORD_MIN_SCORE)
                        last_prompt_t = now
                    # "OPEN PRESENT" button (present caught): only relevant when the
                    # cast prompt is not showing, so skip the check when it is.
                    if not prompt_on and now - last_present_t >= PRESENT_REEVAL:
                        present = self.present_score()
                        present_on = present[0] >= PRESENT_MIN_SCORE
                        last_present_t = now
                    elif prompt_on:
                        present_on = False
                else:
                    prompt_on = False
                    present_on = False

            # ---- state machine
            if state == "IDLE":
                if bar:
                    end_search()
                    start_reel()
                elif prompt_on:
                    if search_on:
                        # Pond reached while searching. Restore the camera to a level, far-medium
                        # view: first rotate the steep top-down camera toward the pond (angle from
                        # the view direction to the pond blob), then level + partial zoom-in, then
                        # look around in 45-degree steps for the prompt (scan fallback).
                        self.debug_shot("pond_reached")
                        turn_px = 0
                        try:
                            pimg = wgc_image()
                            pond_now = find_pond(pimg) if pimg is not None else None
                            if pond_now is not None:
                                pcx, pcy = pond_now[1], pond_now[2]
                                turn_deg = math.degrees(math.atan2(pcx - 960.0, -(pcy - 560.0)))
                                if abs(turn_deg) > 22.0:
                                    turn_px = int(max(-1400, min(1400, turn_deg * 7.78)))
                        except Exception:  # noqa: BLE001
                            turn_px = 0
                        self.log(f"pond reached (prompt badge {prompt[0]:.2f} at {prompt[1]}, "
                                 f"lake {prompt[3]:.2f}, face turn {turn_px} px) -> restoring the camera")
                        if turn_px and not self.args.monitor:
                            self.look_rel(turn_px, 0)
                        end_search(restore_camera=True)
                        prompt_scan_left = 8
                        t_prompt_scan = 0.0
                        t_state = time.time()
                        last_prompt_t = 0.0
                        continue
                    self.just_relogged = False
                    self.log(f"cast prompt found (badge {prompt[0]:.2f} at {prompt[1]}, lake {prompt[3]:.2f}) -> holding E")
                    if self.args.monitor:
                        t_state = time.time()
                        go("WAIT_BITE")
                    else:
                        self.debug_shot("prompt")
                        self.cast_and_confirm()
                        if stop_requested():
                            return None
                        go("WAIT_BITE")
                    max_bang = 0
                    last_prompt_t = 0.0
                    continue
                elif present_on:
                    end_search()
                    self.open_present_if_visible(present[0], present[1])
                    last_present_t = 0.0
                    last_prompt_t = 0.0
                    continue
                else:
                    # ---- "find the pond": zoom out, look down from above, spot the pond as the
                    # biggest dark-blue water blob, walk to it until the "Lake" prompt shows,
                    # then restore the camera (used after rejoining / being pushed away)
                    grace = RELOG_GRACE if self.just_relogged else IDLE_SEARCH_AFTER
                    if self.background and not self.args.monitor and now - t_state > grace:
                        # Background mode cannot turn the camera (mouse look is raw input), so the
                        # top-down pond search is impossible. Use the local W/S/E recovery once,
                        # then let it count as a tamper (rejoin or stop).
                        self.log("cast prompt not visible - background mode cannot rotate the camera to "
                                 "search for the pond; trying local recovery at the bank")
                        if self.register_tamper("cast prompt lost (background mode: no camera search)"):
                            return "relog"
                        go("STUCK")
                        continue
                    if (prompt_scan_left > 0 and not search_on and not self.args.monitor
                            and now - t_prompt_scan > 0.30):
                        # after the pond search restored the camera: look around in 45-degree
                        # steps to find the "E Lake ..." prompt again
                        t_prompt_scan = now
                        prompt_scan_left -= 1
                        self.look_rel(SEARCH_TURN_PX * 2, 0)
                        last_prompt_t = 0.0
                    elif not self.args.monitor and now - t_state > grace and prompt_scan_left <= 0:
                        if not search_on:
                            search_on = True
                            search_phase = "prep"
                            search_step = 0
                            t_search = 0.0
                            t_search_start = now
                            search_stuck_legs = 0
                            self.log("cast prompt not visible -> searching for the pond "
                                     "(zoom out, look down, find the water)")
                            self.wsend("[search] Cast prompt not visible - searching for the pond.")
                            self.debug_shot("search")
                        if now - t_search_start > SEARCH_MAX_TIME:
                            end_search(restore_camera=True)
                            if self.register_tamper(f"pond not reached in {SEARCH_MAX_TIME:.0f}s of searching"):
                                return "relog"
                            go("IDLE")
                            continue
                        if search_phase == "prep":
                            # 1) zoom out as far as possible, 2) tilt the camera to look down
                            for _ in range(SEARCH_ZOOM_OUT_TAPS):
                                self.inp.key_down(VK_O)
                                self.sleep(0.05)
                                self.inp.key_up(VK_O)
                                self.sleep(0.06)
                            self.look_rel(0, SEARCH_TILT_CLAMP)      # park at the down pitch clamp
                            self.look_rel(0, -SEARCH_TILT_BACK)      # back up to the steep top-down view
                            self.sleep(0.35)
                            search_phase = "scan"
                            search_step = 0
                            t_search = 0.0
                        elif now - t_search > SEARCH_STEP_GAP:
                            t_search = now
                            img = None
                            try:
                                img = wgc_image()
                            except Exception:  # noqa: BLE001
                                img = None
                            if img is None:
                                try:
                                    img = grab((0, 0, 1920, 1080))
                                except Exception:  # noqa: BLE001
                                    img = None
                            pond = find_pond(img) if img is not None else None
                            if self.ui_state is not None:
                                self.ui_state["portal_pos"] = None if pond is None else (pond[1], pond[2])
                            if search_phase == "scan":
                                if pond is not None:
                                    search_phase = "approach"
                                    search_area = pond[0]
                                    search_stuck_legs = 0
                                    self.log(f"pond spotted at ({pond[1]:.0f}, {pond[2]:.0f}), "
                                             f"area {pond[0]} px -> approaching")
                                    if self.inp.rmb:
                                        self.inp.rmb_up()
                                else:
                                    # nothing in view: turn in ~22 degree steps
                                    self.look_rel(SEARCH_TURN_PX, 0)
                                    search_step += 1
                                    if search_step >= SEARCH_TURN_STEPS_FULL:
                                        # full circle without seeing water: move somewhere new
                                        search_step = 0
                                        self.hold_key(VK_W, SEARCH_WALK_BLIND)
                                        t_search = time.time()
                            elif search_phase == "approach":
                                if pond is None:
                                    # lost sight of the pond (walked past it or turned): scan again
                                    search_phase = "scan"
                                    search_step = 0
                                else:
                                    area, pcx = pond[0], pond[1]
                                    if area >= SEARCH_POND_CLOSE_AREA:
                                        # standing right at / in the pond: step back onto the bank
                                        self.inp.rmb_up()
                                        self.hold_key(VK_S, 0.35)
                                        self.sleep(0.25)
                                        search_phase = "scan"
                                        search_step = 0
                                        t_search = time.time()
                                        last_prompt_t = 0.0
                                    else:
                                        if area > search_area * 1.02:
                                            search_area = area
                                            search_stuck_legs = 0
                                        dx = pcx - 960.0
                                        if abs(dx) > 70:
                                            turn = int(max(-420.0, min(420.0, dx * 0.5)))
                                            self.look_rel(turn, 0)
                                        else:
                                            # pond ahead: walk toward it
                                            leg = SEARCH_WALK_LEG_LONG if area < 30000 else SEARCH_WALK_LEG
                                            self.hold_key(VK_W, leg)
                                            t_search = time.time()
                                            last_prompt_t = 0.0
                                            search_stuck_legs += 1
                                            if search_stuck_legs >= 6:
                                                # not getting any closer (obstacle): sidestep + rescan
                                                search_stuck_legs = 0
                                                self.hold_key(VK_S, 0.30)
                                                self.look_rel(140, 0)
                                                search_phase = "scan"
                                                search_step = 0

            elif state == "WAIT_BITE":
                # while waiting, the "!" matters most: hook first, then look for the bar
                if bang:
                    self.log(f"bite! ('!' detected px={bang_px} comp={bang_info}) -> hook click")
                    if not self.args.monitor:
                        self.debug_shot("bite")
                        self.hook_click()
                    hook_clicks = 1
                    go("HOOK_WAIT")
                elif bar:
                    start_reel()
                elif (time.time() - t_state) > self.wait_bite_timeout:
                    self.log(f"no bite for {self.wait_bite_timeout:.0f}s "
                             f"(max red px seen near the head: {max_bang})")
                    if self.register_tamper(f"no bite for {self.wait_bite_timeout:.0f}s"):
                        return "relog"
                    steps = 0
                    go("STUCK")

            elif state == "HOOK_WAIT":
                if bar:
                    start_reel()
                elif bang and (time.time() - t_state) > 0.10 and hook_clicks < HOOK_MAX_CLICKS:
                    if not self.args.monitor:
                        self.hook_click()
                    hook_clicks += 1
                    t_state = time.time()
                elif (time.time() - t_state) > HOOK_WAIT_TIMEOUT:
                    self.log(f"bar did not appear {HOOK_WAIT_TIMEOUT:.1f}s after hook click -> waiting again")
                    go("WAIT_BITE")

            elif state == "REEL":
                if hud is None:
                    none_streak += 1
                else:
                    none_streak = 0
                if none_streak >= 3:
                    self.inp.release_all()
                    dur = time.time() - t_reel
                    if dur < REEL_MIN_DURATION:
                        self.debug_shot("false_alarm")
                        self.log(f"bar vanished after only {dur:.2f}s -> false alarm / interrupted, not counting it")
                        if self.register_tamper(f"reel interrupted after {dur:.2f}s"):
                            return "relog"
                        # no line in the water any more: recover at the bank and recast
                        steps = 0
                        t_step = 0.0
                        go("AFTER")
                    else:
                        self.catch_count += 1
                        self.tampers_since_catch = 0
                        self.save_reel_log(reel_log)
                        # "rare reward" proxy: the teal box is smaller the rarer the catch is.
                        # box_ratio = median zone height / track height during this reel.
                        box_ratio = box_ratio_median(box_ratios)
                        rare = box_ratio is not None and box_ratio <= self.rare_box_ratio
                        if rare:
                            self.rare_count += 1
                        box_txt = ""
                        if box_ratio is not None:
                            box_txt = f", box {box_ratio * 100:.0f}%" + (", RARE" if rare else "")
                        self.log(f"bar gone after {dur:.2f}s -> catch/reel finished (#{self.catch_count}, "
                                 f"{len(reel_log)} controller steps{box_txt})")
                        self.wsend(f"[catch] Fish/reel #{self.catch_count} finished after {dur:.1f}s "
                                   f"(total catches {self.catch_count}, presents {self.present_count}, "
                                   f"rare {self.rare_count}{box_txt}).")
                        self.just_relogged = False
                        self.debug_shot("caught")
                        steps = 0
                        t_step = 0.0
                        last_present_t = 0.0
                        last_prompt_t = 0.0
                        go("AFTER")
                elif hud is not None:
                    t = time.time()
                    zc = hud["zc"]
                    err = 0.0
                    if hud["tall"]:
                        # successful catch animation: keep the mouse held, ride it out
                        if not self.args.monitor:
                            self.inp.lmb_down()
                        hold = True
                    else:
                        fish = hud["fish"] if hud["fish"] > 0 else last_fish
                        if fish is None:
                            fish = zc
                        last_fish = fish
                        if prev_zc is not None and t_prev is not None and t > t_prev:
                            dt = t - t_prev
                            vz = EMA_V * ((zc - prev_zc) / dt) + (1 - EMA_V) * vz
                            vf = EMA_VF * ((fish - prev_fish) / dt) + (1 - EMA_VF) * vf
                        prev_zc, prev_fish, t_prev = zc, fish, t
                        err = (zc - fish) + (vz - vf) * self.lookahead
                        if err > self.deadband:
                            hold = True
                        elif err < -self.deadband:
                            hold = False
                        if not self.args.monitor:
                            if hold:
                                self.inp.lmb_down()
                            else:
                                self.inp.lmb_up()
                    reel_log.append((round(t - t_reel, 3), int(hold), int(hud["tall"]),
                                     hud["zt"], hud["zb"], round(zc, 1), hud["fish"],
                                     hud["fish_px"],
                                     "" if hud["prog"] is None else round(hud["prog"], 3), round(err, 1)))
                    if not hud["tall"]:
                        tr = hud["track"]
                        track_h = tr[3] - tr[1]
                        if track_h > 0:
                            box_ratios.append(hud["zh"] / float(track_h))

            elif state == "AFTER":
                # right after a catch the HUD lingers for a moment while it fades out - ignore it
                if bar and (time.time() - t_state) > 0.8:
                    start_reel()
                elif present_on:
                    # a present was caught: it blocks fishing until opened
                    self.open_present_if_visible(present[0], present[1])
                    t_state = time.time()
                    last_present_t = 0.0
                    last_prompt_t = 0.0
                elif (time.time() - t_state) > AFTER_SETTLE:
                    if prompt_on:
                        go("IDLE")
                    elif steps < len(self.after_w_steps) and (time.time() - t_step) > W_STEP_GAP:
                        dur = self.after_w_steps[steps]
                        if steps == 0:
                            self.log(f"catch nudge: stepping W {dur:.3f}s back up to the bank")
                        else:
                            self.log(f"stepping W {dur:.3f}s to get the cast prompt back "
                                     f"(step {steps + 1}/{len(self.after_w_steps)})")
                        if not self.args.monitor:
                            self.hold_key(VK_W, dur)
                        steps += 1
                        t_step = time.time()
                        last_prompt_t = 0.0
                    elif (time.time() - t_state) > self.after_timeout:
                        self.log("cast prompt did not come back after catch")
                        if self.register_tamper("cast prompt did not come back after a catch"):
                            return "relog"
                        steps = 0
                        go("STUCK")

            elif state == "STUCK":
                now2 = time.time()
                if bang:
                    self.log(f"bite! ('!' detected px={bang_px} comp={bang_info}) -> hook click")
                    if not self.args.monitor:
                        self.hook_click()
                    hook_clicks = 1
                    go("HOOK_WAIT")
                elif bar:
                    start_reel()
                elif present_on:
                    self.open_present_if_visible(present[0], present[1])
                    last_present_t = 0.0
                    last_prompt_t = 0.0
                elif prompt_on:
                    steps = 0
                    go("IDLE")
                elif now2 - t_state > self.stuck_recover_time:
                    self.log(f"no recovery after {self.stuck_recover_time:.0f}s in STUCK")
                    return "relog"
                else:
                    if now2 - t_stuck_shot > STUCK_SCREENSHOT_EVERY:
                        t_stuck_shot = now2
                        self.save_screenshot("stuck")
                        self.log("STUCK: no casting prompt, no '!', no bar and no OPEN PRESENT button. "
                                 "Saved a screenshot; pressing F8 stops the bot.")
                    if now2 - t_stuck_w > STUCK_W_GAP:
                        t_stuck_w = now2
                        dur = STUCK_W_STEPS[stuck_n % len(STUCK_W_STEPS)]
                        stuck_n += 1
                        self.log(f"STUCK: stepping W {dur:.2f}s (back up to the bank)")
                        if not self.args.monitor:
                            self.hold_key(VK_W, dur)
                        last_prompt_t = 0.0
                    elif now2 - t_stuck_e > STUCK_E_GAP and now2 - t_stuck_w > 0.6:
                        t_stuck_e = now2
                        self.log("STUCK: holding E briefly")
                        if not self.args.monitor:
                            self.hold_key(VK_E, 0.60)
                        last_prompt_t = 0.0

            # ---- live status for the GUI
            if self.ui_state is not None:
                self.ui_state.update({
                    "state": state, "focused": True, "user_active": False,
                    "background": bool(self.background),
                    "catches": self.catch_count, "presents": self.present_count,
                    "tampers": self.tamper_count, "relogs": self.relog_count,
                    "rare": self.rare_count,
                    "reel": None if hud is None else {
                        "zt": hud["zt"], "zb": hud["zb"], "zl": hud["zl"], "zr": hud["zr"],
                        "zh": hud["zh"], "zc": hud["zc"], "fish": hud["fish"], "tall": hud["tall"],
                        "prog": hud["prog"], "hold": bool(hold), "fish_px": hud["fish_px"],
                        "track": hud["track"]},
                    "prompt": {"score": prompt[0], "lake": prompt[3], "loc": prompt[1], "on": bool(prompt_on)},
                    "bang": {"on": bool(bang), "px": bang_px, "info": bang_info},
                    "present": {"score": present[0], "loc": present[1], "on": bool(present_on)},
                    "search": bool(search_on),
                })

            # ---- periodic status
            if self.args.monitor and now - t_last_status >= 0.5:
                t_last_status = now
                if hud:
                    self.log(f"[monitor] state={state} bar zc={hud['zc']:.0f} fish={hud['fish']} "
                             f"px={hud['fish_px']} tall={hud['tall']} prog={hud['prog']} "
                             f"prompt={prompt[0]:.2f} lake={prompt[3]:.2f} bang={bang} bang_px={bang_px} present={present[0]:.2f}")
                else:
                    self.log(f"[monitor] state={state} bar=none prompt={prompt[0]:.2f} lake={prompt[3]:.2f} "
                             f"at={prompt[1]} bang={bang} bang_px={bang_px} present={present[0]:.2f}")

            time.sleep(0.004)

    def save_reel_log(self, samples):
        if not samples:
            return
        self.reel_count += 1
        p = os.path.join(self.log_dir, f"reel_{time.strftime('%H%M%S')}_{self.reel_count:02d}.csv")
        try:
            with open(p, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["t", "hold", "tall", "zt", "zb", "zc", "fish", "fish_px", "prog", "err"])
                w.writerows(samples)
        except OSError as exc:
            self.log(f"could not write reel log: {exc}")


def main():
    ap = argparse.ArgumentParser(description="TSB Christmas fishing auto-fisher (screen vision bot)")
    ap.add_argument("--monitor", action="store_true", help="detection only, never sends input")
    ap.add_argument("--seconds", type=float, default=0.0, help="stop after N seconds (0 = run until F8)")
    ap.add_argument("--max-catches", type=int, default=0, help="stop after N catches (0 = unlimited)")
    ap.add_argument("--webhook", default=None, help="Discord webhook URL (overrides config file)")
    ap.add_argument("--private-link", default=None,
                    help="private server link or roblox:// URI used after repeated tampering")
    ap.add_argument("--relog-after", type=int, default=None,
                    help="tamper events before rejoining the game (default 2)")
    ap.add_argument("--private-after", type=int, default=None,
                    help="rejoins before switching to the private server (default 2)")
    ap.add_argument("--no-relog", action="store_true", help="never rejoin, just stop when tampered")
    ap.add_argument("--no-zoom-reset", action="store_true", help="do not reset camera zoom (I+O) at start")
    ap.add_argument("--no-yield", action="store_true",
                    help="do not step aside while you use mouse/keyboard (default: step aside + auto-resume)")
    ap.add_argument("--background", action="store_true",
                    help="EXPERIMENTAL background input via PostMessage. Verified NOT to work with the current "
                         "Roblox client (it ignores posted window messages), so keys/clicks have no effect in-game. "
                         "Kept only as a reference for classic Win32 targets; use the default foreground mode.")
    args = ap.parse_args()
    args.yield_to_user = not args.no_yield
    try:
        return Bot(args).run()
    except KeyboardInterrupt:
        print("\ninterrupted")
        return 0
    finally:
        USER_INPUT.stop()
        wgc_stop()


if __name__ == "__main__":
    sys.exit(main())

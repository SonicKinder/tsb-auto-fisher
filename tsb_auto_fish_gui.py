#!/usr/bin/env python3
"""
TSB Auto Fisher -- control panel (tkinter GUI).

A dark, dashboard-style front-end for tsb_auto_fish.py:

    Dashboard   stat cards (catches / presents / tampers / rejoins), live game preview
                with detection overlays, state-machine strip and activity feed
    Preview     large game preview with the vision overlays and live detector readouts
    Settings    webhook URL, private server link, tamper thresholds, run options
    Logs        scrolling event log

Run:      python tsb_auto_fish_gui.py
Requires: pillow numpy opencv-python-headless (tkinter ships with python.org builds)
"""
import argparse
import ctypes
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from types import SimpleNamespace

from PIL import ImageGrab, Image, ImageTk

import tsb_auto_fish as core

# ----------------------------------------------------------------------------
# Theme
# ----------------------------------------------------------------------------
BG = "#0b1019"
PANEL = "#121a29"
PANEL2 = "#18233a"
PANEL3 = "#1f2c47"
BORDER = "#25324c"
TEXT = "#e9effc"
MUTED = "#8494b0"
DIM = "#5b6a85"
ACCENT = "#2ee6a6"
ACCENT_DK = "#123d33"
BLUE = "#5aa9ff"
BLUE_DK = "#16304f"
WARN = "#ffb547"
WARN_DK = "#42321a"
DANGER = "#ff5d6c"
DANGER_DK = "#421f28"
PURPLE = "#b78bff"

VERSION = "1.0.0"
APP_TITLE = "TSB Auto Fisher"

FONT = "Segoe UI"
STATE_COLORS = {
    "IDLE": BLUE, "WAIT_BITE": PURPLE, "HOOK_WAIT": WARN, "REEL": ACCENT,
    "AFTER": BLUE, "STUCK": DANGER,
}
STATE_TEXT = {
    "IDLE": "Looking for the Lake prompt",
    "WAIT_BITE": "Waiting for the bite '!'",
    "HOOK_WAIT": "Hooked - waiting for the bar",
    "REEL": "Reeling the fish in",
    "AFTER": "Catch done - stepping to the bank",
    "STUCK": "Recovering position",
}
FLOW = ["IDLE", "WAIT_BITE", "HOOK_WAIT", "REEL", "AFTER"]
FLOW_LABEL = {"IDLE": "CAST", "WAIT_BITE": "WAIT BITE", "HOOK_WAIT": "HOOK", "REEL": "REEL", "AFTER": "CATCH"}


def F(size, weight="normal"):
    return (FONT, size, weight)


def rrect(canvas, x1, y1, x2, y2, r, **kw):
    """Rounded rectangle drawn as a smoothed polygon on a Canvas."""
    r = max(0, min(r, abs(x2 - x1) / 2, abs(y2 - y1) / 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, splinesteps=12, **kw)


# ----------------------------------------------------------------------------
# Small custom widgets
# ----------------------------------------------------------------------------
class FlatButton(tk.Canvas):
    """Canvas-drawn rounded button with hover state."""

    def __init__(self, master, text, command=None, bg=ACCENT, fg="#06231a", hover=None,
                 height=40, radius=10, font=None, parent_bg=PANEL, width=None, outline=""):
        super().__init__(master, height=height, width=width or 140, bg=parent_bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._text = text
        self._command = command
        self._bg = bg
        self._hover = hover or self._lighten(bg)
        self._fg = fg
        self._radius = radius
        self._font = font or F(10, "bold")
        self._outline = outline
        self._enabled = True
        self._hovering = False
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<Button-1>", lambda e: self._click())

    @staticmethod
    def _lighten(c):
        try:
            r, g, b = int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)
            return "#%02x%02x%02x" % (min(255, r + 22), min(255, g + 22), min(255, b + 22))
        except Exception:
            return c

    def _set_hover(self, v):
        self._hovering = v
        self._draw()

    def _click(self):
        if self._enabled and self._command:
            self._command()

    def set_text(self, text):
        self._text = text
        self._draw()

    def set_enabled(self, v):
        self._enabled = v
        self.configure(cursor="hand2" if v else "arrow")
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            return
        fill = self._hover if (self._hovering and self._enabled) else self._bg
        if not self._enabled:
            fill = PANEL3
        rrect(self, 1, 1, w - 1, h - 1, self._radius, fill=fill,
              outline=self._outline or fill)
        fg = self._fg if self._enabled else DIM
        self.create_text(w / 2, h / 2, text=self._text, fill=fg, font=self._font)


class Toggle(tk.Canvas):
    """Pill-shaped switch."""

    def __init__(self, master, value=False, command=None, parent_bg=PANEL, width=46, height=26):
        super().__init__(master, width=width, height=height, bg=parent_bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self.value = bool(value)
        self.command = command
        self.w, self.h = width, height
        self.bind("<Button-1>", self._toggle)
        self._draw()

    def _toggle(self, _e=None):
        self.value = not self.value
        self._draw()
        if self.command:
            self.command(self.value)

    def set(self, v, fire=False):
        self.value = bool(v)
        self._draw()
        if fire and self.command:
            self.command(self.value)

    def _draw(self):
        self.delete("all")
        w, h = self.w, self.h
        rrect(self, 1, 1, w - 1, h - 1, (h - 2) / 2, fill=ACCENT if self.value else PANEL3,
              outline=ACCENT if self.value else BORDER)
        kr = h / 2 - 3
        cx = w - h / 2 if self.value else h / 2
        self.create_oval(cx - kr, h / 2 - kr, cx + kr, h / 2 + kr,
                         fill="#06231a" if self.value else MUTED, outline="")


class Card(tk.Frame):
    """Flat panel with a subtle border."""

    def __init__(self, master, bg=PANEL, pad=14, **kw):
        super().__init__(master, bg=bg, highlightbackground=BORDER, highlightthickness=1,
                         bd=0, **kw)
        self.inner = tk.Frame(self, bg=bg)
        self.inner.pack(fill="both", expand=True, padx=pad, pady=pad)


class StatCard(tk.Frame):
    def __init__(self, master, label, accent, sub=""):
        super().__init__(master, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        bar = tk.Frame(self, bg=accent, width=4)
        bar.pack(side="left", fill="y")
        body = tk.Frame(self, bg=PANEL)
        body.pack(side="left", fill="both", expand=True, padx=14, pady=10)
        tk.Label(body, text=label.upper(), bg=PANEL, fg=MUTED, font=F(8, "bold")).pack(anchor="w")
        self.value = tk.Label(body, text="0", bg=PANEL, fg=TEXT, font=F(24, "bold"))
        self.value.pack(anchor="w")
        self.sub = tk.Label(body, text=sub, bg=PANEL, fg=DIM, font=F(8))
        self.sub.pack(anchor="w")

    def set(self, value, sub=None):
        self.value.configure(text=str(value))
        if sub is not None:
            self.sub.configure(text=sub)


# ----------------------------------------------------------------------------
# Application
# ----------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self, page="dashboard", demo=False, geometry="1180x760"):
        super().__init__()
        self.demo = demo
        self.title(f"{APP_TITLE} - v{VERSION}")
        self.geometry(geometry)
        self.minsize(1040, 700)
        self.configure(bg=BG)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._enable_dark_titlebar()

        self.cfg = self.load_cfg()
        if demo:
            # --demo screenshots go into the README: never show the user's own webhook URL
            # or private-server share link (those live in the real config file)
            self.cfg["webhook_url"] = ""
            self.cfg["private_server_link"] = "https://www.roblox.com/share?code=…&type=Server"
        self.ui = {"log": [], "state": "IDLE", "catches": 0, "presents": 0, "tampers": 0,
                   "relogs": 0, "focused": True, "search": False, "reel": None,
                   "prompt": None, "bang": None, "present": None}
        self.lock = threading.Lock()
        self.bot = None
        self.thread = None
        self.running = False
        self.session_start = None
        self.base_catches = 0
        self.base_presents = 0
        self.page = "dashboard"
        self.nav_items = {}
        self._preview_photo = None
        self._preview_job = None
        self._last_preview = 0.0
        self._last_log_seen = 0
        self.log_visible = 0
        self.compact = False
        self._saved_geometry = None
        self._resume_packed = False
        self._fps = 0.0
        self._win_cap = None
        self._build()
        if page in self.pages:
            self.show_page(page)
        if self.demo:
            self._load_demo()
        self._tick()
        self._preview_tick()

    def _enable_dark_titlebar(self):
        if os.environ.get("TSB_GUI_NO_DARK"):
            return
        try:
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id()) or self.winfo_id()
            val = ctypes.c_int(1)
            # DWMWA_USE_IMMERSIVE_DARK_MODE (attribute 20 on current Windows 10/11)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), 4)
        except Exception:
            pass

    # ------------------------------------------------------------ demo data (screenshots)
    def _load_demo(self):
        now = time.time()
        self.running = True
        self.session_start = now - 1367
        self.base_catches = 0
        self.base_presents = 0
        self.ui.update({
            "state": "REEL", "focused": True, "search": False,
            "catches": 14, "presents": 2, "rare": 2, "tampers": 1, "relogs": 1,
            "reel": {"zt": 528, "zb": 593, "zl": 843, "zr": 867, "zh": 65, "zc": 560.5,
                     "fish": 556, "tall": False, "prog": 0.62, "hold": True, "fish_px": 112},
            "prompt": {"score": 0.99, "lake": 0.998, "loc": (983, 540), "on": False},
            "bang": {"on": False, "px": 12, "info": None},
            "present": {"score": 0.08, "loc": (900, 910), "on": False},
            "portal_pos": (1465, 302),
        })
        demo_log = [
            "bot starting: LIVE | relog_after=2 private_after=2 private_link=yes webhook=on",
            "Roblox window: 983264  mode=LIVE",
            "cast prompt found (badge 1.00 at (983, 540), lake 1.00) -> holding E",
            "state IDLE -> WAIT_BITE",
            "bite! ('!' detected px=3265 comp=(2518, 38, 87, 941, 330)) -> hook click",
            "state WAIT_BITE -> HOOK_WAIT",
            "state HOOK_WAIT -> REEL",
            "bar gone after 3.00s -> catch/reel finished (#13, 81 controller steps, box 20%, RARE)",
            "state REEL -> AFTER",
            "OPEN PRESENT button detected (score 0.98, at (825, 908)) -> clicking (893, 917) (present #2)",
            "catch nudge: stepping W 0.075s back up to the bank",
            "state AFTER -> IDLE",
            "cast prompt found (badge 1.00 at (983, 540), lake 1.00) -> holding E",
            "state IDLE -> WAIT_BITE",
            "bite! ('!' detected px=3087 comp=(2520, 34, 96, 943, 374)) -> hook click",
            "state WAIT_BITE -> HOOK_WAIT",
            "state HOOK_WAIT -> REEL",
        ]
        for m in demo_log:
            self._add_log(m)
        self.btn_toggle.set_text("■  Stop bot")
        self.btn_toggle._bg = DANGER
        self.btn_toggle._hover = "#ff7b87"
        self.btn_toggle._fg = "#2a070b"
        self.btn_toggle._draw()

    # ------------------------------------------------------------ config
    def load_cfg(self):
        cfg = {"webhook_url": "", "private_server_link": "", "relog_after_tampers": 2,
               "private_after_relogs": 2,
               "tuning": {"cast_hold_s": core.CAST_HOLD, "after_catch_w_s": core.AFTER_CATCH_W,
                          "wait_bite_timeout_s": core.WAIT_BITE_TIMEOUT, "after_timeout_s": core.AFTER_TIMEOUT,
                          "stuck_recover_time_s": core.STUCK_RECOVER_TIME, "reel_lookahead_s": core.LOOKAHEAD,
                          "reel_deadband_px": core.DEADBAND, "zoom_mode": "outward",
                          "inward_backoff_taps": core.INWARD_BACKOFF_TAPS,
                          "rare_box_ratio": core.RARE_BOX_RATIO},
               "gui": {"monitor": False, "allow_relog": True,
                       "zoom_reset": True, "compact": True,
                       "yield_to_user": True, "background_mode": False}}
        try:
            if os.path.isfile(core.CONFIG_FILE):
                with open(core.CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f) or {}
                g = data.pop("gui", None)
                t = data.pop("tuning", None)
                cfg.update({k: v for k, v in data.items() if k in cfg})
                if isinstance(g, dict):
                    cfg["gui"].update({k: v for k, v in g.items() if k in cfg["gui"]})
                if isinstance(t, dict):
                    cfg["tuning"].update({k: v for k, v in t.items() if k in cfg["tuning"]})
        except Exception:
            pass
        return cfg

    def save_cfg(self):
        data = dict(self.cfg)
        try:
            with open(core.CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception as exc:
            self.set_hint(f"Could not save settings: {exc}")

    # ------------------------------------------------------------ layout
    def _build(self):
        self.full_root = tk.Frame(self, bg=BG)
        self.full_root.pack(fill="both", expand=True)
        self.compact_root = tk.Frame(self, bg=BG)
        self._build_compact()

        self.sidebar = tk.Frame(self.full_root, bg=PANEL, width=236)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        tk.Frame(self.full_root, bg=BORDER, width=1).pack(side="left", fill="y")
        self.main = tk.Frame(self.full_root, bg=BG)
        self.main.pack(side="left", fill="both", expand=True)

        self._build_sidebar()

        self.topbar = tk.Frame(self.main, bg=BG, height=64)
        self.topbar.pack(fill="x", padx=26, pady=(18, 6))
        self.topbar.pack_propagate(False)
        self.page_title = tk.Label(self.topbar, text="Dashboard", bg=BG, fg=TEXT, font=F(19, "bold"))
        self.page_title.pack(side="left")
        self.page_sub = tk.Label(self.topbar, text="Live overview of the fishing loop", bg=BG, fg=MUTED, font=F(10))
        self.page_sub.pack(side="left", padx=(12, 0), pady=(8, 0))

        self.pill_frame = tk.Frame(self.topbar, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        self.pill_frame.pack(side="right", pady=8)
        self.pill_dot = tk.Canvas(self.pill_frame, width=10, height=10, bg=PANEL, highlightthickness=0)
        self.pill_dot.pack(side="left", padx=(10, 4))
        self.pill_label = tk.Label(self.pill_frame, text="Roblox not checked", bg=PANEL, fg=MUTED, font=F(9))
        self.pill_label.pack(side="left", padx=(0, 10))

        self.content = tk.Frame(self.main, bg=BG)
        self.content.pack(fill="both", expand=True, padx=26, pady=(8, 22))

        self.pages = {}
        for name in ("dashboard", "preview", "settings", "logs"):
            fr = tk.Frame(self.content, bg=BG)
            fr.grid(row=0, column=0, sticky="nsew")
            self.content.grid_rowconfigure(0, weight=1)
            self.content.grid_columnconfigure(0, weight=1)
            self.pages[name] = fr
        self._build_dashboard()
        self._build_preview()
        self._build_settings()
        self._build_logs()
        self.show_page("dashboard")

    # ------------------------------------------------------------ compact overlay (mini panel)
    def _build_compact(self):
        cr = self.compact_root
        card = tk.Frame(cr, bg=PANEL, highlightbackground=ACCENT, highlightthickness=1)
        card.pack(fill="both", expand=True)
        top = tk.Frame(card, bg=PANEL)
        top.pack(fill="x", padx=12, pady=(9, 0))
        logo = tk.Canvas(top, width=26, height=26, bg=PANEL, highlightthickness=0)
        logo.pack(side="left")
        rrect(logo, 1, 1, 25, 25, 7, fill=ACCENT)
        logo.create_text(13, 13, text="T", fill="#06231a", font=F(9, "bold"))
        tk.Label(top, text="TSB Auto Fisher", bg=PANEL, fg=TEXT, font=F(10, "bold")).pack(side="left", padx=(8, 0))
        self.cmp_state = tk.Label(top, text="IDLE", bg=PANEL, fg=ACCENT, font=F(9, "bold"))
        self.cmp_state.pack(side="right")
        self.cmp_dot = tk.Canvas(top, width=12, height=12, bg=PANEL, highlightthickness=0)
        self.cmp_dot.pack(side="right", padx=(0, 4))
        self.cmp_desc = tk.Label(card, text="", bg=PANEL, fg=MUTED, font=F(8), anchor="w")
        self.cmp_desc.pack(fill="x", padx=13, pady=(2, 6))
        stats = tk.Frame(card, bg=PANEL2, highlightbackground=BORDER, highlightthickness=1)
        stats.pack(fill="x", padx=12)
        self.cmp_stats = {}
        for i, (key, label, col) in enumerate((("catches", "CATCHES", ACCENT), ("presents", "PRESENTS", WARN),
                                               ("rare", "RARE", PURPLE), ("tampers", "TAMPERS", DANGER),
                                               ("relogs", "REJOINS", BLUE))):
            stats.grid_columnconfigure(i, weight=1, uniform="c")
            cell = tk.Frame(stats, bg=PANEL2)
            cell.grid(row=0, column=i, sticky="ew", pady=6)
            v = tk.Label(cell, text="0", bg=PANEL2, fg=TEXT, font=F(13, "bold"))
            v.pack()
            tk.Label(cell, text=label, bg=PANEL2, fg=col, font=F(6, "bold")).pack()
            self.cmp_stats[key] = v
        btns = tk.Frame(card, bg=PANEL)
        btns.pack(fill="x", padx=12, pady=(9, 3))
        FlatButton(btns, "Open panel", command=self._expand_panel, bg=PANEL3, fg=TEXT, hover=PANEL3,
                   height=30, parent_bg=PANEL, width=132, outline=BORDER, font=F(9, "bold")).pack(side="left")
        FlatButton(btns, "■  Stop", command=self.stop_bot, bg=DANGER, fg="#2a070b", hover="#ff7b87",
                   height=30, parent_bg=PANEL, width=116, font=F(9, "bold")).pack(side="right")
        tk.Label(card, text="F8 stops the bot  ·  stays on top while Roblox keeps focus",
                 bg=PANEL, fg=DIM, font=F(7)).pack(pady=(0, 6))

    # ------------------------------------------------------------ sidebar
    def _build_sidebar(self):
        sb = self.sidebar
        brand = tk.Frame(sb, bg=PANEL)
        brand.pack(fill="x", padx=18, pady=(20, 18))
        logo = tk.Canvas(brand, width=40, height=40, bg=PANEL, highlightthickness=0)
        logo.pack(side="left")
        rrect(logo, 1, 1, 39, 39, 11, fill=ACCENT)
        logo.create_text(20, 20, text="TSB", fill="#06231a", font=F(10, "bold"))
        tt = tk.Frame(brand, bg=PANEL)
        tt.pack(side="left", padx=(10, 0))
        tk.Label(tt, text="Auto Fisher", bg=PANEL, fg=TEXT, font=F(13, "bold")).pack(anchor="w")
        tk.Label(tt, text="vision bot  ·  Roblox", bg=PANEL, fg=DIM, font=F(8)).pack(anchor="w")

        tk.Label(sb, text="MENU", bg=PANEL, fg=DIM, font=F(8, "bold")).pack(anchor="w", padx=22, pady=(6, 6))
        for key, label, glyph in (("dashboard", "Dashboard", "◈"), ("preview", "Live preview", "▣"),
                                  ("settings", "Settings", "⚙"), ("logs", "Activity log", "☰")):
            row = tk.Frame(sb, bg=PANEL, cursor="hand2")
            row.pack(fill="x", padx=12, pady=2)
            bar = tk.Frame(row, bg=PANEL, width=3, height=26)
            bar.pack(side="left", padx=(0, 8))
            ic = tk.Label(row, text=glyph, bg=PANEL, fg=MUTED, font=F(11), width=2)
            ic.pack(side="left")
            lb = tk.Label(row, text=label, bg=PANEL, fg=MUTED, font=F(10, "normal"), anchor="w")
            lb.pack(side="left", fill="x", expand=True, pady=7)
            for w in (row, bar, ic, lb):
                w.bind("<Button-1>", lambda e, k=key: self.show_page(k))
                w.bind("<Enter>", lambda e, k=key: self._nav_hover(k, True))
                w.bind("<Leave>", lambda e, k=key: self._nav_hover(k, False))
            self.nav_items[key] = (row, bar, ic, lb)

        # bottom control card
        card = tk.Frame(sb, bg=PANEL2, highlightbackground=BORDER, highlightthickness=1)
        card.pack(side="bottom", fill="x", padx=14, pady=16)
        inner = tk.Frame(card, bg=PANEL2)
        inner.pack(fill="x", padx=12, pady=12)
        head = tk.Frame(inner, bg=PANEL2)
        head.pack(fill="x")
        self.sb_dot = tk.Canvas(head, width=12, height=12, bg=PANEL2, highlightthickness=0)
        self.sb_dot.pack(side="left", pady=2)
        self.sb_state = tk.Label(head, text="IDLE", bg=PANEL2, fg=TEXT, font=F(11, "bold"))
        self.sb_state.pack(side="left", padx=(6, 0))
        self.sb_desc = tk.Label(inner, text="Bot is not running", bg=PANEL2, fg=MUTED, font=F(8),
                                justify="left", anchor="w", wraplength=178)
        self.sb_desc.pack(fill="x", pady=(3, 8))
        self.btn_toggle = FlatButton(inner, "▶  Start bot", command=self.toggle_bot, bg=ACCENT,
                                     fg="#06231a", height=40, parent_bg=PANEL2)
        self.btn_toggle.pack(fill="x")
        self.btn_resume = FlatButton(inner, "▶  Return to game", command=self._resume_to_game, bg=PANEL3,
                                     fg=TEXT, hover=PANEL3, height=34, parent_bg=PANEL2, outline=ACCENT,
                                     font=F(9, "bold"))
        tk.Label(inner, text="F8 stops the bot from anywhere", bg=PANEL2, fg=DIM, font=F(8)).pack(pady=(8, 0))

        # mini stats
        self.sb_mini = tk.Label(sb, text="", bg=PANEL, fg=DIM, font=F(8), justify="left")
        self.sb_mini.pack(side="bottom", anchor="w", padx=22, pady=(0, 4))

    def _nav_hover(self, key, on):
        if key == self.page:
            return
        row, bar, ic, lb = self.nav_items[key]
        col = TEXT if on else MUTED
        for w in (row, bar, ic, lb):
            w.configure(bg=PANEL2 if on else PANEL)
        for w in (ic, lb):
            w.configure(fg=col)

    def show_page(self, key):
        self.page = key
        for k, (row, bar, ic, lb) in self.nav_items.items():
            active = (k == key)
            for w in (row, bar, ic, lb):
                w.configure(bg=PANEL2 if active else PANEL)
            bar.configure(bg=ACCENT if active else (PANEL2 if active else PANEL))
            ic.configure(fg=ACCENT if active else MUTED)
            lb.configure(fg=TEXT if active else MUTED, font=F(10, "bold" if active else "normal"))
        titles = {"dashboard": ("Dashboard", "Live overview of the fishing loop"),
                  "preview": ("Live preview", "Screen capture with vision detection overlays"),
                  "settings": ("Settings", "Webhook, private server, tamper recovery and run options"),
                  "logs": ("Activity log", "Everything the bot logged this and previous sessions")}
        self.page_title.configure(text=titles[key][0])
        self.page_sub.configure(text=titles[key][1])
        self.pages[key].tkraise()

    # ------------------------------------------------------------ dashboard page
    def _build_dashboard(self):
        pg = self.pages["dashboard"]
        pg.grid_columnconfigure(0, weight=1)

        pg.grid_rowconfigure(2, weight=1)
        pg.grid_rowconfigure(1, weight=0)
        pg.grid_rowconfigure(0, weight=0)
        stats = tk.Frame(pg, bg=BG)
        stats.grid(row=0, column=0, sticky="ew")
        for i in range(5):
            stats.grid_columnconfigure(i, weight=1, uniform="s")
        self.card_catches = StatCard(stats, "Catches", ACCENT, "session 0 / total 0")
        self.card_presents = StatCard(stats, "Presents", WARN, "auto-unboxed")
        self.card_rare = StatCard(stats, "Rare catches", PURPLE, "small box")
        self.card_tampers = StatCard(stats, "Tamper events", DANGER, "since catch 0")
        self.card_relogs = StatCard(stats, "Rejoins", BLUE, "0 / 2 before private")
        for i, c in enumerate((self.card_catches, self.card_presents, self.card_rare,
                               self.card_tampers, self.card_relogs)):
            c.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 8, 0))

        # flow strip
        flow_card = Card(pg, pad=12)
        flow_card.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self.flow_canvas = tk.Canvas(flow_card.inner, height=42, bg=PANEL, highlightthickness=0)
        self.flow_canvas.pack(fill="x")
        self.flow_canvas.bind("<Configure>", lambda e: self._draw_flow(self.ui.get("state", "IDLE")))
        self._flow_state = None

        mid = tk.Frame(pg, bg=BG)
        mid.grid(row=2, column=0, sticky="nsew", pady=(10, 0))
        mid.grid_columnconfigure(0, weight=3)
        mid.grid_columnconfigure(1, weight=2)
        mid.grid_rowconfigure(0, weight=1)

        prev = Card(mid, pad=12)
        prev.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        head = tk.Frame(prev.inner, bg=PANEL)
        head.pack(fill="x", pady=(0, 8))
        tk.Label(head, text="LIVE PREVIEW", bg=PANEL, fg=MUTED, font=F(8, "bold")).pack(side="left")
        self.dash_prev_note = tk.Label(head, text="capture paused", bg=PANEL, fg=DIM, font=F(8))
        self.dash_prev_note.pack(side="right")
        self.dash_prev = tk.Canvas(prev.inner, bg="#070b12", highlightthickness=0)
        self.dash_prev.pack(fill="both", expand=True)
        self.dash_prev.bind("<Configure>", lambda e: self._redraw_preview())

        act = Card(mid, pad=12)
        act.grid(row=0, column=1, sticky="nsew")
        tk.Label(act.inner, text="ACTIVITY", bg=PANEL, fg=MUTED, font=F(8, "bold")).pack(anchor="w", pady=(0, 6))
        self.feed = tk.Text(act.inner, bg=PANEL, fg=TEXT, font=F(9), relief="flat", bd=0,
                            highlightthickness=0, wrap="word", height=14, state="disabled",
                            cursor="arrow", padx=0, spacing1=2, spacing3=3)
        self.feed.pack(fill="both", expand=True)
        self.feed.tag_configure("time", foreground=DIM, font=F(8))
        self.feed.tag_configure("info", foreground=TEXT)
        self.feed.tag_configure("good", foreground=ACCENT)
        self.feed.tag_configure("warn", foreground=WARN)
        self.feed.tag_configure("bad", foreground=DANGER)
        self.feed.tag_configure("state", foreground=BLUE)
        self.feed.tag_configure("muted", foreground=MUTED)

    def _draw_flow(self, state):
        c = self.flow_canvas
        c.delete("all")
        w, h = c.winfo_width(), max(1, c.winfo_height())
        if w < 50:
            return
        n = len(FLOW)
        gap = 26
        chip_w = (w - gap * (n - 1)) / n
        for i, st in enumerate(FLOW):
            x1 = i * (chip_w + gap)
            x2 = x1 + chip_w
            active = (st == state) or (state == "STUCK" and st == "AFTER")
            done = False
            if state in FLOW and state != st:
                done = FLOW.index(st) < FLOW.index(state)
            fill = ACCENT if active else (ACCENT_DK if done else PANEL2)
            outline = ACCENT if active else BORDER
            rrect(c, x1, 6, x2, h - 6, 9, fill=fill, outline=outline)
            fg = "#06231a" if active else (ACCENT if done else MUTED)
            c.create_text((x1 + x2) / 2, h / 2, text=FLOW_LABEL[st], fill=fg, font=F(9, "bold"))
            if i < n - 1:
                ax = x2 + gap / 2
                c.create_line(ax - 6, h / 2, ax + 5, h / 2, fill=DIM, width=2)
                c.create_line(ax + 1, h / 2 - 4, ax + 6, h / 2, ax + 1, h / 2 + 4, fill=DIM, width=2)
        if state == "STUCK":
            c.create_text(w - 4, 2, text="recovering", fill=DANGER, font=F(7, "bold"), anchor="ne")

    # ------------------------------------------------------------ preview page
    def _build_preview(self):
        pg = self.pages["preview"]
        pg.grid_columnconfigure(0, weight=1)
        pg.grid_rowconfigure(0, weight=1)
        card = Card(pg, pad=12)
        card.grid(row=0, column=0, sticky="nsew")
        self.big_prev = tk.Canvas(card.inner, bg="#070b12", highlightthickness=0)
        self.big_prev.pack(fill="both", expand=True)
        self.big_prev.bind("<Configure>", lambda e: self._redraw_preview())

        side = tk.Frame(pg, bg=BG, width=250)
        side.grid(row=0, column=1, sticky="ns", padx=(12, 0))
        side.grid_propagate(False)
        self.readout = {}
        dcard = Card(side, pad=14)
        dcard.pack(fill="x")
        tk.Label(dcard.inner, text="DETECTOR READOUT", bg=PANEL, fg=MUTED, font=F(8, "bold")).pack(anchor="w", pady=(0, 8))
        for key, label in (("zone", "Zone centre y"), ("fish", "Fish centre y"), ("err", "Tracking error"),
                           ("hold", "Mouse hold"), ("prog", "Progress"), ("prompt", "Lake prompt"),
                           ("bang", "Bite marker '!'"), ("present", "OPEN PRESENT"), ("portal", "Pond (search)")):
            row = tk.Frame(dcard.inner, bg=PANEL)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=label, bg=PANEL, fg=MUTED, font=F(9)).pack(side="left")
            v = tk.Label(row, text="--", bg=PANEL, fg=TEXT, font=F(9, "bold"))
            v.pack(side="right")
            self.readout[key] = v

        lcard = Card(side, pad=14)
        lcard.pack(fill="x", pady=(10, 0))
        tk.Label(lcard.inner, text="OVERLAY LEGEND", bg=PANEL, fg=MUTED, font=F(8, "bold")).pack(anchor="w", pady=(0, 6))
        for col, txt in ((ACCENT, "Teal zone (reel bar)"), (WARN, "Fish icon"), (BLUE, "Fish / 'Lake' prompt"),
                         (DANGER, "Bite marker '!' search box"), ("#ffd166", "OPEN PRESENT button"),
                         (DIM, "HUD capture region")):
            r = tk.Frame(lcard.inner, bg=PANEL)
            r.pack(fill="x", pady=2)
            tk.Label(r, text="■", bg=PANEL, fg=col, font=F(9)).pack(side="left")
            tk.Label(r, text=txt, bg=PANEL, fg=MUTED, font=F(9)).pack(side="left", padx=(6, 0))
        tk.Label(side, text="Overlays show what the vision layer currently detects.\n"
                            "Captured from the Roblox window only, ~30 times per second.", bg=BG, fg=DIM, font=F(8),
                 justify="left", wraplength=240).pack(anchor="w", pady=(10, 0))

    # ------------------------------------------------------------ settings page
    def _build_settings(self):
        pg = self.pages["settings"]
        pg.grid_columnconfigure(0, weight=1)
        pg.grid_rowconfigure(0, weight=1)        # scrollable cards take the space
        pg.grid_rowconfigure(1, weight=0)        # save bar stays pinned at the bottom

        # --- scrollable body (the page holds several cards)
        outer = tk.Frame(pg, bg=BG)
        outer.grid(row=0, column=0, sticky="nsew")
        canvas = tk.Canvas(outer, bg=BG, highlightthickness=0, bd=0)
        vsb = tk.Scrollbar(outer, orient="vertical", command=canvas.yview, width=12,
                           bg=PANEL2, troughcolor=BG, activebackground=PANEL3, relief="flat", bd=0)
        inner = tk.Frame(canvas, bg=BG)
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        canvas.configure(yscrollcommand=vsb.set)
        canvas.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self._settings_canvas = canvas
        self.bind_all("<MouseWheel>", self._on_settings_wheel)

        inner.grid_columnconfigure(0, weight=1, uniform="cfgcol")
        inner.grid_columnconfigure(1, weight=1, uniform="cfgcol")
        left = tk.Frame(inner, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        right = tk.Frame(inner, bg=BG)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        # --- integrations
        c1 = Card(left, pad=16)
        c1.pack(fill="x")
        tk.Label(c1.inner, text="INTEGRATIONS", bg=PANEL, fg=MUTED, font=F(8, "bold")).pack(anchor="w")
        tk.Label(c1.inner, text="Discord webhook URL", bg=PANEL, fg=TEXT, font=F(10)).pack(anchor="w", pady=(10, 2))
        self.e_webhook = self._entry(c1.inner)
        self.e_webhook.pack(fill="x", ipady=5)
        self.e_webhook.insert(0, self.cfg.get("webhook_url", ""))
        tk.Label(c1.inner, text="Posts catch / present / tamper / relog / stop events. Leave empty to disable.",
                 bg=PANEL, fg=DIM, font=F(8), wraplength=440, justify="left").pack(anchor="w", pady=(4, 10))
        self.btn_test_hook = FlatButton(c1.inner, "Send test message", command=self.test_webhook,
                                        bg=PANEL3, fg=TEXT, hover=PANEL3, height=32, parent_bg=PANEL, width=170,
                                        outline=BORDER)
        self.btn_test_hook.pack(anchor="w")

        tk.Label(c1.inner, text="Private server link", bg=PANEL, fg=TEXT, font=F(10)).pack(anchor="w", pady=(16, 2))
        self.e_private = self._entry(c1.inner)
        self.e_private.pack(fill="x", ipady=5)
        self.e_private.insert(0, self.cfg.get("private_server_link", ""))
        tk.Label(c1.inner, text="Used automatically after repeated tampering. Paste the invite link as copied\n"
                                "from Roblox (…/share?code=…&type=Server), a legacy privateServerLinkCode\n"
                                "link, or a roblox:// URI.",
                 bg=PANEL, fg=DIM, font=F(8), wraplength=440, justify="left").pack(anchor="w", pady=(4, 0))

        # --- fishing tuning (numbers; saved in config "tuning" and read by the bot)
        t = self.cfg.get("tuning", {})
        self._num_specs = []
        ct = Card(left, pad=16)
        ct.pack(fill="x", pady=(12, 0))
        tk.Label(ct.inner, text="FISHING TUNING", bg=PANEL, fg=MUTED, font=F(8, "bold")).pack(anchor="w")
        self.tg_zoom_in = self._toggle_row(
            ct.inner, "Close-up zoom mode (inward)", str(t.get("zoom_mode", "outward")).lower() == "inward",
            "On: at start (and after a pond search) the camera zooms fully IN, then backs off a few taps - the reel HUD, "
            "prompt and bite marker are much bigger, so detection is a lot more accurate. "
            "Off: the classic outward view (max zoom out, then a few taps in) with a wider field of view.")
        self.num_inward_backoff = self._num(ct.inner, "Inward zoom back-off (O taps)", "inward_backoff_taps", t,
                                            core.INWARD_BACKOFF_TAPS, 0, 12, 1.0, "%.0f",
                                            "How many O taps to zoom back out after reaching the closest zoom in close-up mode (0 = stay at the closest zoom).")
        self.num_cast_hold = self._num(ct.inner, "Cast hold E (s)", "cast_hold_s", t, core.CAST_HOLD,
                                       0.20, 3.0, 0.05, "%.2f",
                                       "How long E is held to cast. If the cast prompt is still there afterwards, E is held again (up to 3 tries).")
        self.num_after_w = self._num(ct.inner, "Post-catch W nudge (s)", "after_catch_w_s", t, core.AFTER_CATCH_W,
                                     0.0, 1.0, 0.025, "%.3f",
                                     "First tiny W tap right after reeling in (catching nudges you back a bit). If the prompt isn't back, a few slightly longer W taps follow - the bot never presses S here.")
        self.num_rare_box = self._num(ct.inner, "Rare catch box ratio (≤)", "rare_box_ratio", t, core.RARE_BOX_RATIO,
                                      0.05, 0.60, 0.01, "%.2f",
                                      "A catch counts as RARE when its teal box height is at most this fraction of the reel track height (smaller box = rarer fish; 0.22 = 22 %).")
        self.num_bite_timeout = self._num(ct.inner, "Bite timeout (s)", "wait_bite_timeout_s", t, core.WAIT_BITE_TIMEOUT,
                                          3.0, 120.0, 1.0, "%.0f",
                                          "Seconds to wait for the red \"!\" after casting before counting a tamper.")
        self.num_after_timeout = self._num(ct.inner, "Post-catch timeout (s)", "after_timeout_s", t, core.AFTER_TIMEOUT,
                                           2.0, 60.0, 1.0, "%.0f",
                                           "Seconds to get the cast prompt back after a catch before going to STUCK recovery.")
        self.num_stuck_time = self._num(ct.inner, "Stuck recovery time (s)", "stuck_recover_time_s", t, core.STUCK_RECOVER_TIME,
                                        3.0, 120.0, 1.0, "%.0f",
                                        "How long the local W / E recovery keeps trying while STUCK before rejoining.")

        cr = Card(left, pad=16)
        cr.pack(fill="x", pady=(12, 0))
        tk.Label(cr.inner, text="REEL CONTROLLER", bg=PANEL, fg=MUTED, font=F(8, "bold")).pack(anchor="w")
        self.num_lookahead = self._num(cr.inner, "Velocity look-ahead (s)", "reel_lookahead_s", t, core.LOOKAHEAD,
                                       0.0, 1.0, 0.01, "%.2f",
                                       "How far ahead the zone / fish velocities are projected when deciding to hold or release LMB.")
        self.num_deadband = self._num(cr.inner, "Deadband (px)", "reel_deadband_px", t, core.DEADBAND,
                                      0.25, 20.0, 0.25, "%.2f",
                                      "Tracking error needed before the bot flips the mouse hold state; larger = calmer, smaller = tighter.")

        # --- recovery
        c2 = Card(right, pad=16)
        c2.pack(fill="x")
        tk.Label(c2.inner, text="TAMPER RECOVERY", bg=PANEL, fg=MUTED, font=F(8, "bold")).pack(anchor="w")
        self.e_relog_after = self._spin(c2.inner, "Rejoin after N tamper events", self.cfg.get("relog_after_tampers", 2), 1, 9)
        self.e_private_after = self._spin(c2.inner, "Switch to private server after N rejoins", self.cfg.get("private_after_relogs", 2), 1, 9)
        g = self.cfg.get("gui", {})
        self.tg_relog = self._toggle_row(c2.inner, "Allow rejoining the game", g.get("allow_relog", True),
                                         "Off = the bot simply stops when it would need to rejoin.")
        self.tg_zoom = self._toggle_row(c2.inner, "Reset camera zoom on start (I + O)", g.get("zoom_reset", True),
                                        "Drives the camera to the chosen zoom mode's working distance when a session begins (see Close-up zoom mode in Fishing tuning).")
        self.tg_monitor = self._toggle_row(c2.inner, "Monitor mode (detect only, no input)", g.get("monitor", False),
                                           "Watch the detectors work without sending any mouse / keyboard input.")
        self.tg_compact = self._toggle_row(c2.inner, "Mini overlay while running", g.get("compact", True),
                                           "On: the panel shrinks to a small always-on-top card so you can watch it while Roblox keeps focus. Off: the full window stays open (behind the game).")
        self.tg_yield = self._toggle_row(c2.inner, "Step aside while I use mouse & keyboard", g.get("yield_to_user", True),
                                         "Real input (not the bot's own) pauses the bot instantly and releases all keys; it resumes ~12 s after you stop touching mouse/keyboard.")
        self.tg_background = self._toggle_row(c2.inner, "Background mode (keep using my mouse & keyboard)", g.get("background_mode", False),
                                             "EXPERIMENTAL - verified NOT to work with the current Roblox client (it ignores posted "
                                             "window messages / PostMessage), so keys and clicks do nothing in-game. Kept only as a "
                                             "reference for classic Win32 targets. Leave this off and use the default foreground input.")

        c3 = Card(right, pad=16)
        c3.pack(fill="x", pady=(12, 0))
        tk.Label(c3.inner, text="HOW TAMPER RECOVERY WORKS", bg=PANEL, fg=MUTED, font=F(8, "bold")).pack(anchor="w", pady=(0, 6))
        tk.Label(c3.inner, text=(
            "• A tamper event is anything that interrupts fishing: no bite, an interrupted\n"
            "   reel, or the Lake prompt not coming back after a catch.\n"
            "• The bot first tries to recover on its own: short W-only steps and brief E holds at the bank.\n"
            "• Once the tamper count since the last catch reaches the limit, it rejoins\n"
            "   the game via roblox://, zooms out, looks down from above and walks to the pond again.\n"
            "• After the configured number of rejoins it switches to your private server\n"
            "   link, if one is set. Four rejoins in a row without a catch = it stops."),
            bg=PANEL, fg=MUTED, font=F(8), justify="left").pack(anchor="w")

        # --- pinned save bar
        bar = tk.Frame(pg, bg=BG)
        bar.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        FlatButton(bar, "Save settings", command=self.save_settings, bg=ACCENT, fg="#06231a",
                   height=38, parent_bg=BG, width=150).pack(side="left")
        FlatButton(bar, "Open logs folder", command=self.open_logs, bg=PANEL3, fg=TEXT, hover=PANEL3,
                   height=38, parent_bg=BG, width=150, outline=BORDER).pack(side="left", padx=(10, 0))
        self.lbl_saved = tk.Label(bar, text="", bg=BG, fg=ACCENT, font=F(9))
        self.lbl_saved.pack(side="left", padx=(12, 0))

    def _on_settings_wheel(self, event):
        """Mouse wheel scrolls the settings cards (only while the Settings page is showing)."""
        if getattr(self, "page", None) != "settings" or self.compact:
            return
        canvas = getattr(self, "_settings_canvas", None)
        if canvas is None or event.delta == 0:
            return
        steps = int(-event.delta / 120) or (-1 if event.delta > 0 else 1)
        try:
            canvas.yview_scroll(steps * 2, "units")
        except Exception:
            pass

    def _num(self, master, label, key, section, default, lo, hi, step, fmt, hint=""):
        """Numeric tuning row (label + entry box; plain text fields, so decimals like 0.075
        are never silently re-rounded the way a tk.Spinbox with from/to does).
        Returns its StringVar; specs are clamped in _collect_tuning."""
        try:
            val = float(section.get(key, default))
        except (TypeError, ValueError):
            val = float(default)
        row = tk.Frame(master, bg=PANEL)
        row.pack(fill="x", pady=(10, 0))
        tk.Label(row, text=label, bg=PANEL, fg=TEXT, font=F(10)).pack(side="left")
        var = tk.StringVar(value=fmt % val)
        box = tk.Entry(row, textvariable=var, width=7, justify="center",
                       bg=PANEL2, fg=TEXT, insertbackground=TEXT, relief="flat",
                       highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
                       font=F(10, "bold"))
        box.pack(side="right", ipady=3)
        self._num_specs.append((var, key, float(default), lo, hi, fmt))
        if hint:
            tk.Label(master, text=hint, bg=PANEL, fg=DIM, font=F(8), wraplength=440,
                     justify="left").pack(anchor="w", pady=(2, 0))
        return var

    def _collect_tuning(self):
        """Read + clamp every tuning field, write the clean value back into the UI and return the dict."""
        tun = {}
        for var, key, default, lo, hi, fmt in self._num_specs:
            try:
                v = float(str(var.get()).replace(",", ".").strip())
            except (TypeError, ValueError):
                v = default
            if v != v:                       # NaN
                v = default
            v = max(lo, min(hi, v))
            var.set(fmt % v)
            tun[key] = float(var.get())
        return tun

    def _entry(self, master):
        return tk.Entry(master, bg=PANEL2, fg=TEXT, insertbackground=TEXT, relief="flat",
                        highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
                        font=F(10), width=44)

    def _spin(self, master, label, value, lo, hi):
        row = tk.Frame(master, bg=PANEL)
        row.pack(fill="x", pady=(10, 0))
        tk.Label(row, text=label, bg=PANEL, fg=TEXT, font=F(10)).pack(side="left")
        var = tk.StringVar(value=str(value))
        box = tk.Spinbox(row, from_=lo, to=hi, textvariable=var, width=4, justify="center",
                         bg=PANEL2, fg=TEXT, buttonbackground=PANEL3, relief="flat",
                         highlightthickness=1, highlightbackground=BORDER, font=F(10, "bold"),
                         insertbackground=TEXT)
        box.pack(side="right")
        return var

    def _toggle_row(self, master, label, value, hint=""):
        row = tk.Frame(master, bg=PANEL)
        row.pack(fill="x", pady=(12, 0))
        col = tk.Frame(row, bg=PANEL)
        col.pack(side="left", fill="x", expand=True)
        tk.Label(col, text=label, bg=PANEL, fg=TEXT, font=F(10)).pack(anchor="w")
        if hint:
            tk.Label(col, text=hint, bg=PANEL, fg=DIM, font=F(8), justify="left", wraplength=330).pack(anchor="w")
        t = Toggle(row, value=value)
        t.pack(side="right")
        return t

    # ------------------------------------------------------------ logs page
    def _build_logs(self):
        pg = self.pages["logs"]
        pg.grid_rowconfigure(1, weight=1)
        pg.grid_columnconfigure(0, weight=1)
        bar = tk.Frame(pg, bg=BG)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        FlatButton(bar, "Open logs folder", command=self.open_logs, bg=PANEL3, fg=TEXT, hover=PANEL3,
                   height=34, parent_bg=BG, width=150, outline=BORDER).pack(side="left")
        FlatButton(bar, "Reload events.log", command=self.reload_log_file, bg=PANEL3, fg=TEXT,
                   hover=PANEL3, height=34, parent_bg=BG, width=150, outline=BORDER).pack(side="left", padx=(10, 0))
        card = Card(pg, pad=10)
        card.grid(row=1, column=0, sticky="nsew")
        self.log_text = tk.Text(card.inner, bg="#0a0f18", fg=TEXT, font=("Consolas", 9), relief="flat",
                                bd=0, highlightthickness=0, wrap="word", state="disabled", padx=10, pady=8)
        self.log_text.pack(side="left", fill="both", expand=True)
        sb = tk.Scrollbar(card.inner, command=self.log_text.yview, bg=PANEL3, troughcolor=PANEL,
                          relief="flat", bd=0, width=12)
        sb.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=sb.set)
        for tag, col in (("time", DIM), ("info", TEXT), ("good", ACCENT), ("warn", WARN),
                         ("bad", DANGER), ("state", BLUE), ("muted", MUTED)):
            self.log_text.tag_configure(tag, foreground=col)
        self.reload_log_file()

    # ------------------------------------------------------------ helpers
    def set_hint(self, text):
        try:
            self.lbl_saved.configure(text=text)
            self.after(3500, lambda: self.lbl_saved.configure(text=""))
        except Exception:
            pass

    def open_logs(self):
        try:
            os.startfile(core.BASE_DIR + os.sep + "logs")
        except Exception:
            pass

    def _classify(self, msg):
        low = msg.lower()
        if msg.startswith("state "):
            return "state"
        if "catch/reel finished" in low or "present #" in low or "cast prompt found" in low:
            return "good"
        if "tamper" in low or "stuck" in low or "false alarm" in low or "did not" in low or "no bite" in low or "searching" in low:
            return "warn"
        if "relgo" in low or "stop" in low or "giving up" in low or "error" in low or "failed" in low:
            return "bad"
        if msg.startswith("["):
            return "muted"
        return "info"

    def _add_log(self, msg):
        ts = time.strftime("%H:%M:%S")
        self.feed.configure(state="normal")
        self.feed.insert("end", ts + "  ", "time")
        self.feed.insert("end", msg + "\n", self._classify(msg))
        # keep the feed to ~120 lines
        n = int(self.feed.index("end-1c").split(".")[0])
        if n > 120:
            self.feed.delete("1.0", f"{n - 120}.0")
        self.feed.see("end")
        self.feed.configure(state="disabled")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", ts + "  ", "time")
        self.log_text.insert("end", msg + "\n", self._classify(msg))
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def reload_log_file(self):
        try:
            path = os.path.join(core.BASE_DIR, "logs", "events.log")
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()[-400:]
                self.log_text.configure(state="normal")
                self.log_text.delete("1.0", "end")
                for ln in lines:
                    ln = ln.rstrip("\n")
                    body = ln[11:] if len(ln) > 11 and ln[4] == "-" else ln
                    ts = ln[11:19] if len(ln) > 19 else ""
                    msg = ln[21:] if len(ln) > 21 else body
                    self.log_text.insert("end", ts + "  ", "time")
                    self.log_text.insert("end", msg + "\n", self._classify(msg))
                self.log_text.see("end")
                self.log_text.configure(state="disabled")
        except Exception:
            pass

    # ------------------------------------------------------------ settings actions
    def _collect_settings(self):
        try:
            relog_after = max(1, int(self.e_relog_after.get()))
        except Exception:
            relog_after = 2
        try:
            private_after = max(1, int(self.e_private_after.get()))
        except Exception:
            private_after = 2
        tuning = self._collect_tuning()
        tuning["zoom_mode"] = "inward" if bool(self.tg_zoom_in.value) else "outward"
        self.cfg = {
            "webhook_url": self.e_webhook.get().strip(),
            "private_server_link": self.e_private.get().strip(),
            "relog_after_tampers": relog_after,
            "private_after_relogs": private_after,
            "tuning": tuning,
            "gui": {"monitor": bool(self.tg_monitor.value), "allow_relog": bool(self.tg_relog.value),
                    "zoom_reset": bool(self.tg_zoom.value), "compact": bool(self.tg_compact.value),
                    "yield_to_user": bool(self.tg_yield.value),
                    "background_mode": bool(self.tg_background.value)},
        }
        return self.cfg

    def save_settings(self):
        self._collect_settings()
        self.save_cfg()
        self.set_hint("Settings saved to tsb_auto_fish_config.json")

    def test_webhook(self):
        url = self.e_webhook.get().strip()
        wh = core.Webhook(url)
        if not wh.enabled:
            self.set_hint("Enter a valid Discord webhook URL first")
            return
        wh.send("[test] TSB Auto Fisher webhook test - the connection works.")
        self.set_hint("Test message queued to the webhook")

    # ------------------------------------------------------------ bot control
    def toggle_bot(self):
        if self.demo:
            return
        if self.running:
            self.stop_bot()
        else:
            self.start_bot()

    def start_bot(self):
        self._collect_settings()
        self.save_cfg()
        g = self.cfg["gui"]
        args = SimpleNamespace(
            monitor=bool(g["monitor"]), seconds=0.0, max_catches=0,
            webhook=self.cfg["webhook_url"] or None,
            private_link=self.cfg["private_server_link"] or None,
            relog_after=int(self.cfg["relog_after_tampers"]),
            private_after=int(self.cfg["private_after_relogs"]),
            no_relog=not bool(g["allow_relog"]),
            no_zoom_reset=not bool(g["zoom_reset"]),
            yield_to_user=bool(g.get("yield_to_user", True)),
            background=bool(g.get("background_mode", False)),
        )
        core.STOP_EVENT.clear()
        self.bot = core.Bot(args)
        self.ui.update({"state": "IDLE", "catches": 0, "presents": 0, "rare": 0, "tampers": 0, "relogs": 0,
                        "focused": True, "reel": None, "prompt": None, "bang": None, "present": None,
                        "search": False, "background": bool(g.get("background_mode", False))})
        bot = self.bot
        bot.ui_state = self.ui
        orig_log = bot.log

        def log_and_push(msg):
            orig_log(msg)
            self._add_log(msg)

        bot.log = log_and_push
        # our own window pauses the bot without it stealing focus back from us
        try:
            core.PAUSE_OK_HWNDS.add(int(self.winfo_id()))
            core.PAUSE_OK_HWNDS.add(int(self.wm_frame(), 16))
        except Exception:
            pass
        self.session_start = time.time()
        self.base_catches = self.bot.catch_count
        self.base_presents = self.bot.present_count
        self.running = True
        self.btn_toggle.set_text("■  Stop bot")
        self.btn_toggle._bg = DANGER
        self.btn_toggle._hover = "#ff7b87"
        self.btn_toggle._fg = "#2a070b"
        self.btn_toggle._draw()
        self.thread = threading.Thread(target=self._run_bot, daemon=True)
        self.thread.start()
        # Foreground mode: shrink to the mini overlay so Roblox keeps keyboard/mouse focus.
        # Background mode: leave the panel as it is - Roblox needs no focus, so you can
        # keep the dashboard open and use the PC normally while the bot fishes.
        if g.get("background_mode", False):
            pass
        elif g.get("compact", True):
            self.after(120, self._enter_compact)
        else:
            self.after(120, self._focus_game)

    def _run_bot(self):
        try:
            self.bot.run()
        except Exception as exc:  # noqa: BLE001
            self._add_log(f"bot crashed: {exc}")
        finally:
            self.running = False
            try:
                self.after(0, self._on_bot_finished)
            except Exception:
                pass

    def _on_bot_finished(self):
        if self.compact:
            self._exit_compact(focus=True)
        self.btn_resume.pack_forget()
        self._resume_packed = False
        self.btn_toggle.set_text("▶  Start bot")
        self.btn_toggle._bg = ACCENT
        self.btn_toggle._hover = FlatButton._lighten(ACCENT)
        self.btn_toggle._fg = "#06231a"
        self.btn_toggle._draw()
        self.sb_state.configure(text="STOPPED", fg=MUTED)
        self.sb_desc.configure(text="Bot is not running")
        self.sb_dot.delete("all")
        self.sb_dot.create_oval(2, 2, 10, 10, fill=DIM, outline="")

    def _focus_game(self):
        try:
            hwnd = core.find_roblox_window()
            if hwnd:
                core.refocus_roblox(hwnd)
        except Exception:
            pass

    def _enter_compact(self):
        """Shrink to the small always-on-top card and give the keyboard/mouse back to Roblox."""
        if not self.running:
            return
        try:
            if not self.compact:
                self._saved_geometry = self.geometry()
                self.compact = True
                self.full_root.pack_forget()
                self.compact_root.pack(fill="both", expand=True)
                self.minsize(1, 1)
                self.resizable(False, False)
                self.update_idletasks()
                self.geometry("304x190+8+64")
                self.update_idletasks()
                self.attributes("-topmost", True)
            self._focus_game()
        except Exception:
            pass

    def _exit_compact(self, focus=True):
        """Restore the full dashboard window (the bot pauses while it has focus)."""
        if not self.compact:
            return
        self.compact = False
        try:
            self.attributes("-topmost", False)
            self.compact_root.pack_forget()
            self.full_root.pack(fill="both", expand=True)
            self.minsize(1040, 700)
            self.resizable(True, True)
            self.update_idletasks()
            self.geometry(self._saved_geometry or "1180x760+370+150")
            self.deiconify()
            self.lift()
            self.update_idletasks()
            if focus:
                self.focus_force()
                self.attributes("-topmost", True)
                self.after(300, lambda: self.attributes("-topmost", False))
        except Exception:
            pass

    def _expand_panel(self):
        self._exit_compact(focus=True)

    def _resume_to_game(self):
        if self.running and self.bot is not None and getattr(self.bot, "background", False):
            return                       # background mode: nothing to hand over, the bot is already running
        if self.cfg.get("gui", {}).get("compact", True):
            self._enter_compact()
        else:
            self._focus_game()

    def stop_bot(self):
        core.STOP_EVENT.set()
        self.sb_desc.configure(text="Stopping...")

    def on_close(self):
        core.STOP_EVENT.set()
        try:
            core.USER_INPUT.stop()
            core.wgc_stop()
        except Exception:
            pass
        try:
            cfg = self._collect_settings()
            self.save_cfg()
        except Exception:
            pass
        self.destroy()

    # ------------------------------------------------------------ periodic updates
    def _tick(self):
        try:
            self._refresh()
        except Exception:
            pass
        self.after(120, self._tick)

    def _refresh(self):
        u = self.ui
        state = u.get("state", "IDLE")
        focused = u.get("focused", True)
        # sidebar status
        col = STATE_COLORS.get(state, BLUE) if self.running else DIM
        self.sb_dot.delete("all")
        self.sb_dot.create_oval(2, 2, 11, 11, fill=col, outline="")
        if self.demo and self.running:
            col = STATE_COLORS.get(state, BLUE)
            self.sb_dot.create_oval(2, 2, 11, 11, fill=col, outline="")
            self.sb_state.configure(text=state, fg=col)
            self.sb_desc.configure(text=STATE_TEXT.get(state, ""))
        elif not self.running:
            self.sb_state.configure(text="STOPPED", fg=MUTED)
            self.sb_desc.configure(text="Bot is not running")
            self.sb_mini.configure(text="")
        elif not focused and u.get("user_active"):
            self.sb_state.configure(text="PAUSED", fg=WARN)
            self.sb_desc.configure(text="You are using the PC.\nAuto-resumes ~12 s after you stop touching mouse/keyboard.")
        elif not focused:
            self.sb_state.configure(text="PAUSED", fg=WARN)
            self.sb_desc.configure(text="Roblox is not focused.\nClick 'Return to game' or the mini overlay to resume.")
        elif u.get("search"):
            self.sb_state.configure(text="SEARCHING", fg=BLUE)
            self.sb_desc.configure(text="Looking for the fishing pond\n(zoomed out, top-down scan)")
        else:
            self.sb_state.configure(text=state, fg=col)
            self.sb_desc.configure(text=STATE_TEXT.get(state, ""))
        if self.running and u.get("background") and focused:
            self.sb_desc.configure(text="Background input: Roblox runs behind your windows.\n"
                                        + STATE_TEXT.get(state, ""))

        # compact overlay widgets
        if self.compact:
            if not self.running:
                st_txt, st_col, desc = "STOPPED", MUTED, "Bot is not running"
            elif not focused and u.get("user_active"):
                st_txt, st_col, desc = "PAUSED", WARN, "You are using the PC - auto-resuming when idle"
            elif not focused:
                st_txt, st_col, desc = "PAUSED", WARN, "Roblox is not focused"
            elif u.get("search"):
                st_txt, st_col, desc = "SEARCHING", BLUE, "Looking for the fishing pond"
            else:
                st_txt, st_col, desc = state, STATE_COLORS.get(state, BLUE), STATE_TEXT.get(state, "")
            self.cmp_dot.delete("all")
            self.cmp_dot.create_oval(2, 2, 11, 11, fill=st_col, outline="")
            self.cmp_state.configure(text=st_txt, fg=st_col)
            self.cmp_desc.configure(text=desc)
            for k in ("catches", "presents", "rare", "tampers", "relogs"):
                self.cmp_stats[k].configure(text=str(u.get(k, 0)))

        # "Return to game" button is shown while the bot runs in the full-size window
        # (not needed in background mode: the bot never needs the game focused)
        in_background = self.bot is not None and getattr(self.bot, "background", False)
        if self.running and not self.compact and not self.demo and not in_background:
            if not self._resume_packed:
                self.btn_resume.pack(fill="x", pady=(8, 0))
                self._resume_packed = True
        elif self._resume_packed:
            self.btn_resume.pack_forget()
            self._resume_packed = False

        # top pill: Roblox window presence
        hwnd = core.find_roblox_window()
        self.pill_dot.delete("all")
        if hwnd:
            self.pill_dot.create_oval(1, 1, 9, 9, fill=ACCENT, outline="")
            self.pill_label.configure(text="Roblox window found")
        else:
            self.pill_dot.create_oval(1, 1, 9, 9, fill=DANGER, outline="")
            self.pill_label.configure(text="Roblox not running")

        # stats
        catches = u.get("catches", 0)
        presents = u.get("presents", 0)
        rare = u.get("rare", 0)
        tampers = u.get("tampers", 0)
        relogs = u.get("relogs", 0)
        rare_pct = float(self.cfg.get("tuning", {}).get("rare_box_ratio", core.RARE_BOX_RATIO)) * 100.0
        if self.running and self.session_start:
            up = int(time.time() - self.session_start)
            up_s = f"{up // 60}:{up % 60:02d}"
        else:
            up_s = "0:00"
        sess_catches = max(0, catches - self.base_catches) if self.running else 0
        rate = ""
        if self.running and self.session_start:
            el = max(1.0, time.time() - self.session_start)
            rate = f"  ·  {sess_catches / (el / 3600):.0f}/h" if sess_catches else ""
        self.card_catches.set(catches, f"session {sess_catches}{rate}  ·  uptime {up_s}")
        self.card_presents.set(presents, "auto-unboxed")
        self.card_rare.set(rare, f"box ≤ {rare_pct:.0f}% of track · rarer fish = smaller box")
        self.card_tampers.set(tampers, f"rejoin limit after {self.cfg.get('relog_after_tampers', 2)}")
        self.card_relogs.set(relogs, f"private after {self.cfg.get('private_after_relogs', 2)}")
        self.sb_mini.configure(text=f"catches {catches}  ·  rare {rare}  ·  presents {presents}\n"
                                     f"tampers {tampers}  ·  rejoins {relogs}")

        # flow strip
        if getattr(self, "_flow_state", None) != state or self.flow_canvas.winfo_width() > 10 and getattr(self, "_flow_w", 0) != self.flow_canvas.winfo_width():
            self._flow_state = state
            self._flow_w = self.flow_canvas.winfo_width()
            self._draw_flow(state)

        # preview readouts
        reel = u.get("reel")
        if reel:
            self.readout["zone"].configure(text=f"{reel['zc']:.0f}")
            self.readout["fish"].configure(text=f"{reel['fish']}" if reel.get("fish", -1) > 0 else "--")
            if reel.get("fish", -1) > 0:
                self.readout["err"].configure(text=f"{reel['zc'] - reel['fish']:+.1f}")
            else:
                self.readout["err"].configure(text="--")
            self.readout["hold"].configure(text="HOLD" if reel.get("hold") else "release",
                                           fg=ACCENT if reel.get("hold") else MUTED)
            prog = reel.get("prog")
            self.readout["prog"].configure(text=("--" if prog is None else f"{min(max(prog, 0), 1.2) * 100:.0f}%"))
        else:
            for k in ("zone", "fish", "err", "prog"):
                self.readout[k].configure(text="--")
            self.readout["hold"].configure(text="--", fg=TEXT)
        pr = u.get("prompt") or {}
        if pr.get("on"):
            self.readout["prompt"].configure(text=f"visible ({pr.get('lake', 0):.2f})", fg=ACCENT)
        else:
            self.readout["prompt"].configure(text="not found", fg=MUTED)
        bg = u.get("bang") or {}
        self.readout["bang"].configure(text="DETECTED" if bg.get("on") else "no", fg=DANGER if bg.get("on") else MUTED)
        pv = u.get("present") or {}
        self.readout["present"].configure(text="visible" if pv.get("on") else "no", fg=WARN if pv.get("on") else MUTED)
        self.readout["portal"].configure(text="in view" if u.get("portal_pos") else "not visible",
                                         fg=BLUE if u.get("portal_pos") else MUTED)

    # ------------------------------------------------------------ preview rendering
    def _preview_tick(self):
        now = time.time()
        if self.page in ("dashboard", "preview") and not self.compact:
            if now - self._last_preview >= 0.030:
                dt = now - self._last_preview
                self._last_preview = now
                self._redraw_preview(live=True, dt=dt)
        self.after(4, self._preview_tick)

    def _active_canvas(self):
        if self.compact:
            return None
        return self.dash_prev if self.page == "dashboard" else (self.big_prev if self.page == "preview" else None)

    def _redraw_preview(self, live=False, dt=None):
        """Capture ONLY the Roblox window's client area and draw the vision overlays on it."""
        c = self._active_canvas()
        if c is None:
            return
        w, h = c.winfo_width(), c.winfo_height()
        if w < 60 or h < 40:
            return
        rect = core.roblox_client_rect()
        img = None
        if rect:
            try:
                img = core.wgc_image()              # Windows Graphics Capture: Roblox pixels only, no flicker
            except Exception:
                img = None
            if img is None:
                try:
                    img = ImageGrab.grab(bbox=rect, all_screens=False)   # fallback: screen region
                except Exception:
                    img = None
        if img is None or img.size[0] < 50:
            c.delete("all")
            c.create_text(w / 2, h / 2, text="Roblox window not found", fill=MUTED, font=F(10))
            if self.page == "dashboard":
                self.dash_prev_note.configure(text="no Roblox window", fg=DIM)
            return
        rx, ry, rx2, ry2 = rect
        rw, rh = max(1, rx2 - rx), max(1, ry2 - ry)
        img_small = img.resize((w, h), Image.BILINEAR)
        photo = ImageTk.PhotoImage(img_small)
        self._preview_photo = photo
        c.delete("all")
        c.create_image(0, 0, image=photo, anchor="nw")
        sx, sy = w / rw, h / rh

        def T(x, y):
            return (x - rx) * sx, (y - ry) * sy

        def box(x1, y1, x2, y2, col, width=2, dash=None):
            c.create_rectangle((x1 - rx) * sx, (y1 - ry) * sy, (x2 - rx) * sx, (y2 - ry) * sy,
                               outline=col, width=width, dash=dash)

        u = self.ui
        box(*core.HUD_BBOX, DIM, 1, dash=(3, 3))
        reel = u.get("reel")
        if reel:
            tr = reel.get("track")
            if tr:
                box(tr[0], tr[1], tr[2], tr[3], "#3f5c82", 1)
            box(reel["zl"], reel["zt"], reel["zr"], reel["zb"], ACCENT, 2)
            if reel.get("fish", -1) > 0:
                fx, fy = T((reel["zl"] + reel["zr"]) / 2, reel["fish"])
                c.create_oval(fx - 7, fy - 7, fx + 7, fy + 7, outline=WARN, width=2)
                c.create_line(fx + 8, fy, fx + 24, fy, fill=WARN, width=1)
            tx, ty = T(reel["zl"], reel["zt"])
            c.create_text(tx - 6, ty - 2, text="REEL", fill=ACCENT, font=F(7, "bold"), anchor="se")
        pr = u.get("prompt") or {}
        if pr.get("on") and pr.get("loc"):
            px, py = pr["loc"]
            box(px - 46, py - 32, px + 84, py + 30, BLUE, 2)
            tx, ty = T(px - 46, py - 30)
            c.create_text(tx, ty, text="LAKE PROMPT", fill=BLUE, font=F(7, "bold"), anchor="sw")
        zoom_in = self.bot is not None and getattr(self.bot, "zoom_mode", "outward") == "inward"
        b = core.BANG_SUB_CLOSE if zoom_in else core.BANG_SUB
        bx1, by1 = core.CTX_BBOX[0] + b[0], core.CTX_BBOX[1] + b[1]
        bx2, by2 = core.CTX_BBOX[0] + b[2], core.CTX_BBOX[1] + b[3]
        bg = u.get("bang") or {}
        box(bx1, by1, bx2, by2, DANGER if bg.get("on") else "#5a2a33", 2 if bg.get("on") else 1,
            None if bg.get("on") else (2, 4))
        if bg.get("on") and bg.get("info"):
            _a, _w, _h, ix, iy = bg["info"]
            box(ix, iy, ix + _w, iy + _h, DANGER, 2)
        pv = u.get("present") or {}
        if pv.get("on"):
            box(core.PRESENT_REGION[0], core.PRESENT_REGION[1], core.PRESENT_REGION[2],
                core.PRESENT_REGION[3], "#ffd166", 2)
        if self.page == "preview":
            portal = u.get("portal_pos")
            if portal:
                px_, py_ = T(*portal)
                c.create_oval(px_ - 26, py_ - 26, px_ + 26, py_ + 26, outline=PURPLE, width=2)
                c.create_text(px_, py_ - 32, text="POND", fill=PURPLE, font=F(7, "bold"), anchor="s")
        if dt and dt > 0:
            inst = 1.0 / dt
            self._fps = inst if self._fps <= 0 else self._fps * 0.86 + inst * 0.14
        note = f"Roblox window {rw}x{rh}  ·  " + (f"live {self._fps:.0f} fps" if self.running else "idle")
        if self.page == "dashboard":
            self.dash_prev_note.configure(text=note, fg=ACCENT if self.running else DIM)


def main():
    # DPI awareness so tkinter coordinates match the physical 1920x1080 window
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="TSB Auto Fisher control panel")
    ap.add_argument("--page", default="dashboard", choices=("dashboard", "preview", "settings", "logs"))
    ap.add_argument("--demo", action="store_true", help="fill the panel with sample data (for screenshots)")
    ap.add_argument("--geometry", default="1180x760")
    a = ap.parse_args()
    app = App(page=a.page, demo=a.demo, geometry=a.geometry)
    app.mainloop()


if __name__ == "__main__":
    main()

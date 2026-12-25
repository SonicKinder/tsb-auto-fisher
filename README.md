# 🎣 TSB Auto Fisher

**A computer-vision fishing bot for the 2026 Christmas fishing update in *The Strongest Battlegrounds* (Roblox).**

No executor, no injection, no game-memory reading — it only looks at the screen, understands the fishing UI with OpenCV/numpy and plays the minigame with ordinary mouse & keyboard input. Two input backends: classic global Win32 `SendInput` (Roblox in front) or **background input**, which posts keys and clicks straight into the Roblox window so the bot fishes while you keep using your own mouse and keyboard in other apps. Ships with a dark dashboard GUI and a headless CLI, plus tamper recovery, a private-server fallback and Discord webhook notifications.

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?logo=windows&logoColor=white)
![UI](https://img.shields.io/badge/UI-tkinter-2ee6a6)
![Vision](https://img.shields.io/badge/Vision-OpenCV%20%2B%20numpy-5C3EE8?logo=opencv&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)
[![Release](https://img.shields.io/github/v/release/SonicKinder/tsb-auto-fisher?label=release&color=2ee6a6)](https://github.com/SonicKinder/tsb-auto-fisher/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/SonicKinder/tsb-auto-fisher/total?label=downloads&color=5aa9ff)](https://github.com/SonicKinder/tsb-auto-fisher/releases/latest)

> ⚠️ **Heads-up:** third-party automation violates [Roblox's Terms of Use](https://en.help.roblox.com/hc/en-us/articles/203313410) and accounts can be banned. This project is shared for learning/portfolio purposes — use an alt account, and read the [disclaimer](#disclaimer) first.

---

## Screenshots

| Dashboard | Live preview |
| :---: | :---: |
| ![Dashboard](docs/screenshots/dashboard.png) | ![Live preview](docs/screenshots/preview.png) |
| **Settings** | **Activity log** |
| ![Settings](docs/screenshots/settings.png) | ![Activity log](docs/screenshots/logs.png) |

*(Screenshots come from the GUI's `--demo` mode, which fills the panel with sample data and hides the personal webhook URL / private-server link; the preview pane shows a real game frame of the author's own character. The author's machine runs a glass/translucency Windhawk theme — the panel itself is a plain opaque dark window.)*

---

## Features

### The fishing loop
- **Cast** — finds the `E … Lake` interact prompt, holds **E** to cast, then **confirms the cast actually started** (the prompt must disappear) and retries the hold up to 3 times if the game missed it — so the bot never sits in *waiting for a bite* with no line in the water. If all retries fail it logs a clear warning instead of pretending.
- **Bite** — watches for the red **“!”** marker above the character (shape-matched: a tall bright-red component, so red flowers, candy canes and other players' marks are ignored).
- **Hook** — left-clicks the instant the “!” appears.
- **Reel** — plays the hold/release minigame with a predictive deadband controller: *hold LMB* lifts the teal zone, *release* lets it sink; the bot keeps the zone centred on the fish until the progress bar fills.
- **Catch → repeat** — catching nudges the character back from the bank a little, so the bot first taps **W for 0.075 s** (`AFTER_CATCH_W`) to step back up into the prompt zone, then casts again. If the prompt still isn't back, it keeps taking **tiny, progressively longer W-only steps** (`AFTER_W_STEPS`: 0.075, 0.075, 0.10, 0.10, 0.125, 0.15, 0.20 s), checking the prompt every 0.5 s and stopping the moment it returns — it **never presses S** after a catch, so it can't drift away from the lake.
- **Two camera zoom modes** (Settings → *Close-up zoom mode (inward)*, or `tuning.zoom_mode`):
  - **outward** (default) — zoom fully *out* to the max clamp (`O`), then a few `I` taps back in: the classic far view with a wide field of view, small reel HUD, less accurate.
  - **inward** (close-up) — zoom fully *in* to the min clamp (`I`), then **3 `O` taps back out** (`inward_backoff_taps`, default 3): the camera stays close, so the reel HUD, the `E Lake Fish` prompt and the red "!" are ~2× bigger and detection is **much more accurate** — while 3 taps keep the whole "!" marker and the reel HUD comfortably on screen (0–1 tap is so close that the "!" gets cut off at the top). The zoom preset is re-applied after the pond search restores the camera too.
- **Rare catch stats** — the teal box is smaller the rarer the catch is, so the bot measures the box height relative to the reel track for every catch (`box 20%`). Catches whose box is at most `rare_box_ratio` (default **22 %**) of the track height count as **RARE**: the dashboard has a *Rare catches* stat card (also shown in the sidebar, mini overlay and webhook), and every catch log line reports its box size — e.g. `catch/reel finished (#13, 81 controller steps, box 20%, RARE)`.

### Vision that survives zoom, camera moves & weather
- The reeling HUD **scales with camera zoom and shifts with the camera**. The detector first locates the **reel track itself** (the two near-white border lines of its rounded rectangle), then looks for the teal zone, the fish icon (largest connected blob) and the progress meter only inside / next to that track — so pond water, ice, glow or the blue catch burst can't be mistaken for the bar. **Every size test is relative to the track** (gap between the border lines, track height): the same detector handles the small outward-view HUD (zone ≈24–33 × 35–89 px), the close-up HUD of the inward mode (zone ≈41–45 × 86–128 px) **and the much smaller boxes of rare fish** (down to ~10 % of the track height). Several candidate border-line pairs are tried in turn — the rod gauge pole can sit right next to the track and bright scene highlights (snow, aurora) can pollute a column — and the first pair that yields a valid zone wins, so a polluted border column can no longer make the bar "vanish" mid-reel (that was the rare-fish miss).
- **Zoom-aware bite detection** — the red "!" is small in the outward view (~30×58 px) and huge in the close-up view (~60×285 px, the bar can reach the top of the screen), so the marker search box and its size/aspect limits follow the active zoom mode. The prompt matcher tries template scales from 0.80 up to 2.20 to cover `E Lake Cast` (outward) and the bigger `E Lake Fish` (close-up).
- **Camera-zoom normalisation** at session start and after the pond search: the mode's preset clamps at one end (`O` = farthest / `I` = closest, the classic `I`+`O` reset combo is not reliable) and taps back out/in to the working distance.
- **Prompt verification** — the `E` key badge template plus a template for the word **“Lake”**, so other `E` prompts such as *“Snowball Pick up”* near the spawn tree are ignored.
- **“OPEN PRESENT” auto-unbox** — when a present is caught, the button at the bottom of the screen is detected and clicked (custom template; the neighbouring *GIFT* button is never touched).

### Unattended resilience
- **Tamper detection** — anything that interrupts fishing (no bite, an interrupted reel, the prompt not returning) counts as a tamper event.
- **Local recovery** — short W-only steps (`STUCK_W_STEPS`: 0.10, 0.20, 0.30, 0.45 s) and brief E holds at the bank before giving up; no S is pressed in the fishing loop.
- **Rejoin** — once the tamper count since the last catch hits a configurable limit, the bot rejoins the game with a `roblox://` deep link.
- **Find the pond** — when the cast prompt isn't visible (after a rejoin, or after being pushed away from the bank) it **zooms all the way out, tilts the camera to a top-down view, spots the pond as the biggest dark-blue water blob**, steers the camera onto it, walks toward it leg by leg (re-detecting every step, sidestepping if it stops getting closer) until the **`E Lake …`** prompt appears, then tilts back, zooms in again and casts. Works in day, dusk and night.
- **Private-server fallback** — after N rejoins it switches to your private server link automatically.
- **Circuit breaker** — 4 rejoins in a row without a catch and it stops and tells you (via webhook).
- **Mini overlay** — pressing *Start* shrinks the panel to a small always-on-top card (top-left) and hands keyboard/mouse focus back to Roblox, so you can watch the live counters while the bot fish. *Open panel* restores the full dashboard (the bot pauses while the panel has focus; *Return to game* or the mini overlay resumes).
- **Focus guard** (foreground input mode) — pauses and releases every key/button when Roblox is not in the foreground, and tries to bring Roblox back automatically (paused *without* stealing focus while the control panel itself is in front, or while you are actively using the PC). Background mode has no focus guard because it never needs the game in front.
- **Window capture via Windows Graphics Capture** (`windows-capture` package): the preview and the detectors read the Roblox window's own pixels through DWM, so the panel itself, other overlapping windows and the taskbar never appear — and there is **no flicker / white flashing** (an earlier `PrintWindow` approach caused flashes on Roblox's swapchain and was replaced). Falls back to `ImageGrab` automatically if the package is missing.
- **Steps aside while you use the PC** — a low-level input watcher distinguishes real mouse/keyboard activity from the bot's own injected input. The moment you move the mouse or type, the bot releases every key/button and pauses (also mid-reel, so you never click into your video player); about 12 s after you stop touching mouse/keyboard it takes Roblox back and resumes. If the pause cut a cast short, it notices the cast prompt is back on resume and recasts instead of waiting for a bite. Turn it off with *Step aside while I use mouse & keyboard* or `--no-yield`.
- **Background input mode (experimental — does not work with Roblox)** — Settings → *Background mode* or `--background`. Keys and clicks are posted directly to the Roblox window with `PostMessage` (the same technique as [`winput`](https://github.com/rpdg/winput) / [`pygb`](https://github.com/danalite/pygb)). Tested against the live client: the messages are accepted into the window's queue but **Roblox ignores them** (it reads input through Raw Input, not window messages), and posted mouse clicks don't even press the in-game menu button. Use the default foreground input mode; the only reliable way to keep full use of your PC is to run Roblox and the bot inside a VM.
- **Keep-awake** — prevents display/system sleep while running; **F8** (or the Stop button) stops everything instantly.

### Quality-of-life
- **Discord webhook** — catch, present, tamper, rejoin, search, start/stop events (`--webhook` or the Settings tab).
- **Monitor mode** — detectors run without sending any input (`--monitor`).
- **Evidence** — `logs/events.log`, one CSV per reel session, `debug_*.jpg` snapshots on bite / reel start / catch / false alarm, `stuck_*.png` screenshots.

---

## How it works

```
   ┌──────────────────────────── IDLE ◄───────────────────────────┐
   │  "E Lake …" prompt found: hold E for 0.85 s                  │  prompt back
   ▼                                                              │
WAIT_BITE ── red "!" detected ──► left-click hook ──► HOOK_WAIT ──┤ bar appears
   │  no bite for 16 s                                              ▼
   ▼                                                           REEL  (hold / release LMB,
 STUCK  (short W-only steps, brief E) ──► recovered ──► IDLE    deadband + velocity prediction)
   │                                                               │ bar gone for 3 frames
   ▼ tamper limit reached                                          ▼
 rejoin (roblox://)  ──►  zoom out + look down  ──► find pond  AFTER (settle, then W-only steps
   │                                                               │  until the prompt returns)
   ▼ after N rejoins                                               │
 private server link                                            IDLE
```

### Vision pipeline (`tsb_auto_fish.py` → `analyze_hud`)

| Element | How it is detected |
| :--- | :--- |
| **Teal zone** | Muted-teal colour mask inside the HUD region → longest horizontal run per row (gap-merged across the fish icon) → contiguous row blocks → pick the block whose left/right edges are *consistent* (a rectangle, jitter ≤ 4 px). Pond water/ice patches also pass the colour test but jitter, so they are rejected. |
| **Fish icon** | Largest **goldfish (warm), blue, red or green** blob inside the track; size limits are relative to the track interior, so small rare-fish icons and the big close-up icon both work; a huge blob means a glow effect and is ignored. |
| **Progress bar** | Contiguous cyan run (growing upward) in the columns left of the zone. |
| **Bite “!”** | Connected component of bright red above the character's head: area ≥ 700 px, 14–50 px wide, ≥ 48 px tall, aspect 1.9–5.0 (the bar of the “!”). |
| **“Lake” prompt** | Multi-scale `TM_CCOEFF_NORMED` template match of the `E` badge (6 scales) + the word **Lake** template scaled to the badge (verification). |
| **OPEN PRESENT** | `TM_CCOEFF_NORMED` template of the white “OPEN PRESENT” text; click point (893, 917) at 1080p. |
| **Pond (search)** | Largest dark-blue water blob (`B−R > 20`, `B−G > 8`, darker than the ice floes, closed with a 21 px kernel, area ≥ 6000 px) in the top-down search view — the navigation target when the cast prompt is missing. |
| **After a catch** | The reeling HUD lingers for a moment while it fades out, so bars are ignored for 0.8 s after a catch and an interrupted reel (bar vanished < 0.3 s) goes back to bank recovery (`AFTER`) instead of waiting for a bite that can never come. |

### Reel controller

Holding LMB accelerates the zone upward; releasing lets it coast and sink (with inertia). Each frame (~60 Hz):

```
err = (zone_center − fish_y) + (v_zone − v_fish) × 0.12 s     # velocity look-ahead
hold  if err > +2.5 px      release if err < −2.5 px      else keep current state
```

Both velocities are EMA-smoothed; the deadband acts as hysteresis to stop chatter.

### Input layer

A tiny `Input` wrapper (`ctypes`, no external automation libraries) debounces key/button state and guarantees everything is released on pause, error or stop. It has two backends:

| Backend | How | Needs Roblox focused? | Touches real mouse/keyboard? |
| :--- | :--- | :--- | :--- |
| `sendinput` (default) | `user32.SendInput` — scan-code key events and mouse flags | Yes (focus guard + auto-refocus) | Yes — cursor moves, bot yields while you use the PC |
| `background` (`--background`) | `user32.PostMessageW` — `WM_KEYDOWN/UP` (scan code + transition bits), `WM_MOUSEMOVE`, `WM_LBUTTONDOWN/UP` with client coordinates converted via `ScreenToClient` | No | No — nothing is injected globally, cursor is untouched |

Background mode never posts `WM_RBUTTONDOWN`/relative moves: Roblox would capture the real cursor for raw-input mouse look. It also disables the focus guard and yield watcher, and skips the pond search (camera turns are impossible with posted messages).

---

## Installation

**Requirements:** Windows 10/11, Python 3.10+ (python.org build, tkinter included), Roblox running in a **1920×1080** window at (0,0) or fullscreen at 100 % display scaling.

```bash
git clone https://github.com/SonicKinder/tsb-auto-fisher.git
cd tsb-auto-fisher
pip install -r requirements.txt
```

Dependencies: `pillow`, `numpy`, `windows-capture` (pulls OpenCV; used for window-only, flicker-free capture). Without `windows-capture` the bot still works using plain screen grabs.

Or skip the manual steps: download the repo (**Code → Download ZIP**, or `git clone` as above) and just double-click **`start.bat`** — it finds Python 3.10+, installs any missing requirements itself and opens the dashboard.

**No Python?** Grab the prebuilt single-file **[`TSBAutoFisher.exe`](https://github.com/SonicKinder/tsb-auto-fisher/releases/latest)** from the Releases page (built with `build_exe.bat` / PyInstaller). Just run it — `tsb_auto_fish_config.json` and `logs\` are created next to the exe, nothing else to install.

## Usage

### 1. Stand at the pond
Walk to the fishing pond, face the water and equip the rod until the **`E … Lake`** prompt is visible. Keep the Roblox window in the foreground.

### 2. Start the panel

Double-click **`start.bat`** (or run `python tsb_auto_fish_gui.py`). The launcher finds Python 3.10+ (project `.venv`/`venv` first, then the `py` launcher / `PATH`), installs any missing requirements automatically, and opens the dashboard without a console window. Extra arguments are passed through, e.g. `start.bat --page settings` or `start.bat --demo`.

```bat
start.bat
```

1. Press **▶ Start bot** in the sidebar. The panel saves its settings, shrinks to the **mini overlay** (always-on-top card, top-left) and hands focus to Roblox — the panel stays visible while you fish. Click **Open panel** on the card to get the full dashboard back (the bot pauses while the panel is focused; click **▶ Return to game** to resume). Turn *Mini overlay while running* off in Settings if you prefer the full window to stay open instead.
2. Watch **Dashboard** (stat cards, state strip, live preview, activity feed) or **Live preview** (large capture with overlays: teal = reel zone, amber = fish, blue = Lake prompt, red = bite-marker search area, yellow = OPEN PRESENT).
3. **Settings** is where everything is edited and saved (the **Save settings** button writes `tsb_auto_fish_config.json`): the Discord **webhook URL** (with a *Send test message* button) and **private-server link** text fields, the **fishing tuning** (the *Close-up zoom mode (inward)* toggle, inward zoom back-off taps, cast hold, post-catch W nudge, rare catch box ratio, bite timeout, post-catch timeout, stuck recovery time), the **reel controller** numbers (velocity look-ahead, deadband), the tamper-recovery thresholds and all run toggles. Out-of-range or non-numeric values are clamped/reset to defaults and written back into the fields when you save. The cards scroll with the mouse wheel; the save bar stays pinned at the bottom.
4. Press **F8** (anywhere) or **■ Stop bot** to finish. The bot releases all inputs and logs a summary.

Useful flags: `--demo` fills the panel with sample data (for screenshots), `--page settings` opens a page directly.

Prefer the terminal? `start.bat cli <args>` runs the headless CLI through the same launcher (it finds Python and the dependencies first, then pauses on exit so you can read the log), e.g. `start.bat cli --max-catches 20`.

### 3. Or run headless (CLI)

```bash
python tsb_auto_fish.py                         # run until F8 / Ctrl+C
python tsb_auto_fish.py --max-catches 20        # stop after 20 catches
python tsb_auto_fish.py --seconds 900           # stop after 15 minutes
python tsb_auto_fish.py --monitor --seconds 10  # detection only, no input
```

| Flag | Meaning |
| :--- | :--- |
| `--monitor` | Run the detectors and print status; never sends input |
| `--seconds N` / `--max-catches N` | Session limits (0 = unlimited) |
| `--webhook URL` | Discord webhook URL (overrides config) |
| `--private-link LINK` | Private-server invite link (`…/share?code=…&type=Server` or legacy `privateServerLinkCode` link) or a `roblox://` URI |
| `--relog-after N` | Tamper events before rejoining (default 2) |
| `--private-after N` | Rejoins before switching to the private server (default 2) |
| `--no-relog` | Never rejoin — stop instead (recommended while testing) |
| `--no-zoom-reset` | Skip the camera-zoom normalisation at session start |
| `--no-yield` | Do not pause when you use mouse/keyboard (default: step aside, auto-resume after ~12 s idle) |
| `--background` | **Experimental, verified NOT to work with Roblox**: posts keys/clicks with `PostMessage`, which the client ignores. Kept as a reference for classic Win32 targets only |

### 4. Configuration file

`tsb_auto_fish_config.json` — created automatically and edited through the **Settings** page (all fields + **Save settings**). It is git-ignored because it holds your personal webhook URL and private-server link; [`tsb_auto_fish_config.example.json`](tsb_auto_fish_config.example.json) is the template (same defaults, empty secrets). Values in the `tuning` block are read by the bot at start (GUI and CLI alike); missing or invalid entries fall back to the defaults, which are also the module constants at the top of `tsb_auto_fish.py`.

```json
{
  "webhook_url": "",
  "private_server_link": "",
  "relog_after_tampers": 2,
  "private_after_relogs": 2,
  "tuning": {
    "cast_hold_s": 0.85,
    "after_catch_w_s": 0.075,
    "wait_bite_timeout_s": 16.0,
    "after_timeout_s": 8.0,
    "stuck_recover_time_s": 12.0,
    "reel_lookahead_s": 0.12,
    "reel_deadband_px": 2.5,
    "zoom_mode": "outward",
    "inward_backoff_taps": 3,
    "rare_box_ratio": 0.22
  },
  "gui": { "monitor": false, "allow_relog": true, "zoom_reset": true, "compact": true, "yield_to_user": true, "background_mode": false }
}
```

| `tuning` key | Default | What it does |
| :--- | :--- | :--- |
| `cast_hold_s` | 0.85 | Seconds `E` is held to cast (retried up to 3× if the prompt stays visible) |
| `after_catch_w_s` | 0.075 | First tiny `W` nudge after reeling in; a few slightly longer W-only taps (0.075, 0.10, 0.10, 0.125, 0.15, 0.20 s) follow if the prompt isn't back yet — never `S` |
| `wait_bite_timeout_s` | 16 | Seconds to wait for the red "!" after casting |
| `after_timeout_s` | 8 | Seconds to get the prompt back after a catch before `STUCK` recovery |
| `stuck_recover_time_s` | 12 | Seconds of local W/E recovery in `STUCK` before rejoining |
| `reel_lookahead_s` | 0.12 | Velocity look-ahead of the reel controller |
| `reel_deadband_px` | 2.5 | Tracking-error deadband of the reel controller |
| `zoom_mode` | `"outward"` | Camera zoom mode: `"outward"` = classic far view (max zoom out + a few taps in) · `"inward"` = close-up view (max zoom in + a few taps out): much bigger reel HUD / prompt / "!", more accurate detection |
| `inward_backoff_taps` | 3 | How many `O` taps to zoom back out after reaching the closest zoom in `inward` mode (3 keeps the whole "!" and the reel HUD on screen; 0–1 is too close and clips the "!") |
| `rare_box_ratio` | 0.22 | A catch counts as **RARE** when its teal box height is at most this fraction of the reel track height (smaller box = rarer fish) |

### 5. Optional: single-file EXE

```bat
pip install pyinstaller
build_exe.bat
```

produces `dist\TSBAutoFisher.exe` (no console). Config and `logs\` are kept next to the exe.

---

## Discord webhook events

```
[start]   TSB Auto Fisher started (LIVE). relog_after=2, private_after=2, private_link=yes.
[catch]   Fish/reel #14 finished after 3.0s (total catches 14, presents 2, rare 2, box 20%, RARE).
[present] OPEN PRESENT detected -> clicked it (present #2).
[tamper]  no bite for 16s. Count since last catch: 1/2 (total 1, catches 14).
[search]  Cast prompt not visible - searching for the lake.
[relog]   Rejoining the game (public server) (relog #1) after repeated tampering.
[stop]    TSB Auto Fisher stopped. catches=14 presents=2 tampers=1 relogs=1
```

Test the connection with **Settings → Send test message**.

---

## Project structure

```
tsb-auto-fisher/
├─ start.bat                   # launcher: double-click for the GUI, "start.bat cli [args]" for the CLI
├─ tsb_auto_fish.py            # core: vision, input, state machine, tamper recovery, webhook, CLI
├─ tsb_auto_fish_gui.py        # tkinter dashboard (imports the core module)
├─ tsb_auto_fish_config.example.json  # settings template (empty secrets, default tuning)
├─ tsb_auto_fish_config.json   # YOUR settings (webhook / private link / tuning / GUI options) - git-ignored
├─ requirements.txt
├─ build_exe.bat               # PyInstaller one-file build → dist\TSBAutoFisher.exe
├─ docs/screenshots/           # README images (regenerate with tools/capture_screenshots.py)
├─ tools/
│  ├─ capture_screenshots.py   # regenerates docs/screenshots from the GUI's --demo mode
│  └─ tsb_fishing_inspector.lua# early executor-based UI survey (history only, not needed)
└─ logs/                       # created at runtime: events.log, reel CSVs, debug shots
```

## Tuning & adapting

All screen coordinates live at the top of `tsb_auto_fish.py` and assume a **1920×1080** Roblox window:

| Constant | What it is |
| :--- | :--- |
| `HUD_BBOX` | Region containing the reeling HUD (progress meter + track + zone + fish) |
| `CTX_BBOX`, `BANG_SUB` | Around the character: interact prompt, bite “!”, OPEN PRESENT |
| `PRESENT_REGION`, `PRESENT_CLICK` | “OPEN PRESENT” button match area and click point |
| `CAST_HOLD`, `WAIT_BITE_TIMEOUT`, `HOOK_*` | Cast / bite / hook timings — `cast_hold_s` and `wait_bite_timeout_s` are editable in Settings |
| `LOOKAHEAD`, `DEADBAND`, `EMA_V`, `EMA_VF` | Reel controller response — `reel_lookahead_s` and `reel_deadband_px` are editable in Settings |
| `AFTER_CATCH_W`, `AFTER_W_STEPS_REST`, `AFTER_TIMEOUT`, `STUCK_W_STEPS` | Post-catch & recovery W-only step durations (first nudge `after_catch_w_s`, default 0.075 s) |
| `INWARD_ZOOM_IN_TAPS`, `INWARD_BACKOFF_TAPS`, `ZOOM_MODE_*` | Close-up zoom preset (Settings → *Close-up zoom mode (inward)* / `tuning.zoom_mode`) |
| `RELOG_AFTER_TAMPERS`, `PRIVATE_AFTER_RELOGS`, `SEARCH_MAX_TIME` | Tamper recovery rules |

Templates (E badge, “Lake” word, “OPEN PRESENT” text) are embedded as base64 PNGs — crop new ones from `logs/debug_*.jpg` if the UI ever changes.

## Known limitations

- Calibrated for **1920×1080**, Roblox at (0,0) / fullscreen, 100 % display scaling. Other layouts need the constants above adjusted.
- After a rejoin the character spawns at the plaza; the top-down pond search usually finds the way back, but obstacles or very dark/dusk lighting can still make it fail (it then re-searches and eventually rejoins again until it hits the give-up cap).
- Zoom, pitch and pan have no direct API, so they are driven with key taps and relative mouse moves: `O` ? 12 reaches the maximum zoom distance, and the pitch is made deterministic by parking at the downward pitch clamp before backing up to the top-down search view. After the pond is reached the camera is rotated toward it, levelled and zoomed back part-way (`I` ? 4) with a 45? look-around scan as fallback ? the restored camera is therefore approximate, and at some bank spots the camera can still collide with snow banks or candy canes while the character turns during the reel.
- The bot never navigates around the map on its own — start each session standing at the pond.
- Roblox updates can move or restyle the fishing UI; check `logs/` debug shots and re-tune if detection stops working.
- If another window (the panel, chat, etc.) is in front, the bot pauses by design — unless *Background mode* is on.
- Background mode (`--background`) was verified **not** to work with the current Roblox client: the client accepts posted window messages into its queue but its input system does not read them (Raw Input only), so keys and clicks posted this way have no effect in-game. It is kept in the code only as an experimental reference for classic Win32 targets. Foreground `SendInput` (the default) remains the working mode.

## Credits & inspiration

Design ideas were drawn from these open-source projects (no code was copied):

- **[Dimasbdev/Fisch-Flow-Macro](https://github.com/Dimasbdev/Fisch-Flow-Macro)** — pure-vision + SendInput architecture, PD + PWM bar tracking, focus guard, AFK safety cooldowns.
- **[Chizukuo/NTE-auto-fish](https://github.com/Chizukuo/NTE-auto-fish)** — live control-center layout, runtime tuning, vision-health readouts.
- **[Kedawgs/GpoFishingMacro](https://github.com/Kedawgs/GpoFishingMacro)** — velocity prediction / braking for hold-release reeling, on-screen status overlay.
- **[KlisDev/Fishing-Macro](https://github.com/KlisDev/Fishing-Macro)** — capture / vision / controller / engine separation and debugging tools.
- **[cahmichan/btd-macro](https://github.com/cahmichan/btd-macro)** — control panel, failure snapshots, sleep prevention, reconnect circuit breaker.
- **[LolGOL/RobloxMacroSuite](https://github.com/LolGOL/RobloxMacroSuite)** — macro-suite UX, watchdog / mini-HUD ideas.
- **[zyoleina/Anti-AFK](https://github.com/zyoleina/Anti-AFK)** — modern tkinter panel patterns and hotkey conventions.

## Disclaimer

This project is **not affiliated with, endorsed by, or associated with Roblox Corporation or Yielding Arts** (the developer of *The Strongest Battlegrounds*). It automates your own gameplay on your own machine using only screen capture and standard OS input; it does not modify the game, inject code or read game memory. **Automation and third-party tools are against Roblox's Terms of Use and can result in account bans or deletion.** Use at your own risk, preferably on an account you can afford to lose.

## License

[MIT](LICENSE)

# ScreenWatcher

**Local, private keyword detection and auto-clicking for macOS and Windows.**

ScreenWatcher watches your screen, an application window, or a custom region, recognises text with local OCR,
and clicks the keywords and phrases you configure — "Accept all cookies", "Continue", "Retry", an order
number pattern, or an image template. Everything runs on your machine: no cloud services, no telemetry, no
screenshots written to disk.

![Monitoring area with live OCR preview](docs/screenshots/monitoring-dark.png)

> **Safety first.** New profiles start in **dry-run mode**: ScreenWatcher detects keywords and logs where it
> *would* click, without touching the mouse. Verify detections in the live preview, then enable live clicking.
> The emergency-stop shortcut (default <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Esc</kbd>) and moving the
> pointer into any screen corner stop monitoring immediately. Monitoring never starts automatically.

---

## Contents

- [Features](#features)
- [Screenshots](#screenshots)
- [Platform support and verification status](#platform-support-and-verification-status)
- [Installation](#installation)
- [Running ScreenWatcher](#running-screenwatcher)
- [macOS permissions](#macos-permissions)
- [Windows notes](#windows-notes)
- [Using ScreenWatcher](#using-screenwatcher)
- [Global keyboard shortcuts](#global-keyboard-shortcuts)
- [Safety features](#safety-features)
- [OCR engines and preprocessing](#ocr-engines-and-preprocessing)
- [Performance and tuning](#performance-and-tuning)
- [Profiles, settings and data locations](#profiles-settings-and-data-locations)
- [Architecture](#architecture)
- [Development](#development)
- [Testing](#testing)
- [Building executables](#building-executables)
- [Troubleshooting](#troubleshooting)
- [Known limitations](#known-limitations)
- [License](#license)

---

## Features

**Monitoring targets**
- **Entire display** — any connected monitor, including monitors at negative coordinates.
- **Application window** — follows the window as it moves or resizes, pauses while it is minimised, hidden or
  closed, re-attaches when it comes back, and refuses to click when another window covers the target point.
- **Custom region** — drag a rectangle on any monitor with a translucent overlay, or type coordinates.
- Correct coordinates on Retina / HiDPI and mixed-DPI multi-monitor setups (frame pixels are mapped back to
  desktop coordinates using the measured capture scale, never an assumed one).

**Keyword rules** (any number per profile, in priority order)
- Match modes: **exact word/phrase**, **contains**, **regular expression**, **image template**.
- Case-sensitive or insensitive; optional punctuation-insensitive matching.
- **Fuzzy matching** tolerates OCR errors ("Acept al" → "Accept all") with a configurable similarity threshold.
- Multi-word phrases are matched across separate OCR boxes on the same text line; the click lands on the
  matched words only (sub-word precision for *contains* matches).
- Per-rule minimum OCR confidence, enabled flag, priority, cooldown.
- Per-rule click action: left / right / double click, X/Y offset, delay before click, restore mouse position.
- Triggers: **once per appearance**, **continuous** (respecting cooldown), **once per session**,
  **detection only** (log, never click).
- A live "test against sample text" box in the rule editor, and template capture straight from the preview.

**Detection pipeline**
- Apple Vision OCR on macOS (fast, accurate, no install), Tesseract on macOS and Windows.
- Optional preprocessing: grayscale, contrast enhancement (CLAHE), upscaling, adaptive thresholding, noise
  reduction, light/dark background handling (automatic inversion for light-on-dark text).
- **Change detection** skips OCR entirely when nothing changed, and **region-of-interest OCR** re-reads only
  the part of the screen that changed, merged with cached results.
- Separate capture, recognition, action and watchdog threads with a single-slot frame mailbox: stale frames are
  dropped, OCR never overlaps itself, the UI never blocks.
- Appear/disappear hysteresis (N consecutive frames) prevents flicker-induced duplicate clicks.
- The target is **re-validated** before clicking if the frame is older than a threshold or the window moved.

**Application**
- Dashboard with live state, measured statistics (scan rate, OCR latency, capture time, action latency,
  OCR-skip ratio, blocked clicks) and the most recent detection.
- Live preview with OCR boxes, highlighted matches, click crosshairs and the changed region.
- Activity log with filtering, search, and CSV/JSON export.
- Profiles: create, rename, duplicate, delete, import, export (JSON, schema-validated, versioned, migrated,
  written atomically).
- Dark and light themes (or follow the system), system tray / menu bar icon with status and quick actions,
  optional notifications, launch at login, start minimised.
- Diagnostics: an OCR self-test of every engine, available from Settings and as `--self-test`.

## Screenshots

| Dashboard | Keyword rules |
|---|---|
| ![Dashboard](docs/screenshots/dashboard-dark.png) | ![Keyword rules](docs/screenshots/keywords-dark.png) |
| **Activity log** | **Settings** |
| ![Activity log](docs/screenshots/activity-dark.png) | ![Settings](docs/screenshots/settings-dark.png) |
| **Light theme** | **Light theme – preview** |
| ![Dashboard, light](docs/screenshots/dashboard-light.png) | ![Monitoring, light](docs/screenshots/monitoring-light.png) |

Screenshots are rendered by [`scripts/make_screenshots.py`](scripts/make_screenshots.py) from the real
application running against a synthetic demo page, with real Apple Vision OCR.

## Platform support and verification status

| | macOS (Apple Silicon) | macOS (Intel) | Windows 10/11 |
|---|---|---|---|
| Automated test suite | ✅ local (macOS 26, Python 3.14) and CI (`macos-15`, Python 3.12 + 3.13) | ❌ not run | ✅ CI (`windows-latest`, Python 3.12 + 3.13) |
| Real Win32 / Quartz platform layer (read-only tests) | ✅ | ❌ not run | ✅ CI: window enumeration, DPI awareness, hit-testing, elevation, `RegisterHotKey` incl. conflicts, Run-key login item |
| Real OCR integration tests | ✅ Apple Vision + Tesseract | ❌ not run | ✅ CI: Tesseract |
| Packaged app built and `--self-test` passed | ✅ local and CI | ❌ not run | ✅ CI: `ScreenWatcher.exe` with bundled Tesseract |
| End-to-end real capture + OCR + **click** | ✅ (see below) | ❌ not run | ❌ not run |
| Physical multi-monitor / mixed DPI | ✅ single Retina display only | ❌ | ❌ |

On Windows, everything except real clicking has been executed in CI on a GitHub-hosted Windows Server VM (one
virtual display). Automated tests never click real applications, so `SendInput` clicks, mixed-DPI
multi-monitor layouts and UIPI behaviour against elevated applications still need a manual check on a
physical Windows 10/11 machine.

The macOS end-to-end check drove the real engine (Quartz capture at 2× Retina resolution, Apple Vision,
real CGEvent clicks) against a throwaway window in a separate process: the dry-run click point was exactly the
button centre, live clicks landed on the button once per appearance with 52–134 ms frame-to-click latency, the
mouse was restored to its original position, and emergency stop completed in under 100 ms.

## Installation

### Download

Ready-to-run builds are attached to each [GitHub Release](https://github.com/yatu360/mcClicky/releases):

| Platform | File | Requirements |
|---|---|---|
| macOS | `ScreenWatcher-<version>-macos-arm64.zip` | Apple Silicon, macOS 15 or later |
| Windows | `ScreenWatcher-<version>-windows-x64.zip` | Windows 10 or 11, 64-bit. Tesseract is included. |

Neither build is signed with a paid certificate, so expect a warning the first time you open it:
- **macOS:** open **System Settings → Privacy & Security** and click **Open Anyway**.
- **Windows:** SmartScreen shows "Windows protected your PC"; click **More info → Run anyway**.

Each release's notes describe the first launch step by step.

### Requirements (running from source)

- Python **3.12 or newer** (3.12, 3.13 and 3.14 are supported).
- macOS 12+ (Apple Silicon or Intel) or Windows 10/11 (64-bit).
- OCR: on macOS, **Apple Vision** is built in. **Tesseract 5** is optional on macOS and required on Windows
  (unless you use a build with Tesseract bundled).

### From source

```bash
git clone https://github.com/yatu360/mcClicky.git
cd mcClicky
scripts/setup_dev.sh            # macOS: creates .venv and installs ScreenWatcher + dev tools
```

```powershell
git clone https://github.com/yatu360/mcClicky.git
cd mcClicky
powershell -ExecutionPolicy Bypass -File scripts\setup_dev.ps1   # Windows
```

Or manually:

```bash
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

### Installing Tesseract

| Platform | Command |
|---|---|
| macOS | `brew install tesseract` (or `scripts/install_tesseract_macos.sh`) |
| Windows | `winget install UB-Mannheim.TesseractOCR`, `choco install tesseract`, or `scripts\install_tesseract_windows.ps1` |

ScreenWatcher finds Tesseract automatically — bundled copy, `PATH`, Homebrew and the standard Windows install
folders — or you can point to it in **Settings → Recognition → Tesseract path**. Additional languages: install
the matching `*.traineddata` and enter codes such as `eng+deu` in the language field.

## Running ScreenWatcher

```bash
screenwatcher                   # GUI (installed entry point)
python -m screenwatcher         # same, from the source tree
screenwatcher --minimized       # start hidden in the tray / menu bar
screenwatcher --debug           # verbose logging for this run
screenwatcher --self-test       # print dependency + OCR diagnostics and exit (no GUI)
screenwatcher --version
```

Packaged builds:

- macOS: `dist/ScreenWatcher.app` — double-click, or `open dist/ScreenWatcher.app`.
- Windows: `dist\ScreenWatcher\ScreenWatcher.exe`.

Only one instance runs at a time. Monitoring is **never resumed automatically** after a restart — you always
press Start.

## macOS permissions

ScreenWatcher asks for two permissions and explains them in **Settings → Application → Permissions…** (also
shown automatically on first launch when something is missing):

| Permission | Needed for | Where |
|---|---|---|
| **Screen Recording** | Capturing the screen or a window. Without it macOS returns only the desktop wallpaper and window titles are hidden. | System Settings → Privacy & Security → Screen & System Audio Recording |
| **Accessibility** | Moving the mouse and clicking (live mode). Not needed for dry-run. | System Settings → Privacy & Security → Accessibility |

- After granting Screen Recording, **quit and reopen** ScreenWatcher — macOS applies it on restart.
- When running from source, the permissions belong to the app that launched Python (Terminal, iTerm, VS Code…),
  not to ScreenWatcher.
- Rebuilt or moved `.app` bundles have a new code signature and may need to be re-approved (remove the old
  entry with "−" and add the app again).
- ScreenWatcher never bypasses these protections: protected content (DRM video, secure input fields, windows
  that opt out of capture) appears blank to it, and it does not attempt to work around that.

Global shortcuts use the Carbon hot-key API, which needs no extra permission.

## Windows notes

- ScreenWatcher declares per-monitor-v2 DPI awareness so coordinates are physical pixels on every monitor,
  including mixed-DPI setups.
- **Elevated windows:** Windows blocks input from a normal process into a window running as administrator
  (UIPI). ScreenWatcher detects this and refuses the click with an explanation instead of clicking silently
  into nothing. Run ScreenWatcher as administrator only if you really need to automate an elevated application.
- <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Esc</kbd> is reserved by Windows for Task Manager, so the default
  emergency-stop shortcut is likely to be unavailable there. If registration fails ScreenWatcher reports it on
  the dashboard and in Settings → Shortcuts; choose another combination (for example <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Pause</kbd>).
  The corner failsafe and the Emergency stop button always work.
- Some applications (games with anti-cheat, protected media) ignore synthetic input; ScreenWatcher does not try
  to circumvent that.

## Using ScreenWatcher

1. **Choose what to watch** — *Monitoring area*: pick a display, an application window (with search and
   "Show selected window"), or draw a region (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>R</kbd> works from
   anywhere). ScreenWatcher's own windows are masked out of every capture and can never be clicked, so the
   preview cannot become a target.
2. **Add keyword rules** — *Keyword rules → Add rule*. Choose the match mode, trigger and click action; type a
   sample sentence in the editor to check the match instantly. Drag priorities with *Higher/Lower priority*.
3. **Test** — *Monitoring area → Test OCR now* runs one capture and shows every recognised word, each match,
   the exact click point (select a row to flash it on screen) and the timings.
4. **Start in dry-run** — *Dashboard → Start monitoring*. The activity log shows "Would left click at (x, y)".
5. **Go live** — *Disable dry-run…* asks for confirmation. Keywords that are still visible are then clicked;
   simulated dry-run clicks never consume a real one.

### Trigger modes

| Trigger | Behaviour |
|---|---|
| Once per appearance | Clicks once when the keyword appears; re-arms after it has disappeared for *N* frames. Best for buttons and dialogs. |
| Continuous | Clicks every time it is visible, no more often than the rule's cooldown. |
| Once per session | Clicks the first time only, until monitoring is restarted. |
| Detection only | Logs detections, never clicks. |

When several rules match in the same frame only the highest-priority one acts, and the screen is fully re-read
before the next action, so a click that changes the screen is never followed by a click on stale content.

### Image templates

Choose *Image template* as the match mode and either pick a PNG or capture one from the live preview. Templates
remember the capture scale they were taken at, so a template captured on a Retina display still matches on a
1× display (enable *Search several scales* for UIs that zoom).

## Global keyboard shortcuts

| Default | Action |
|---|---|
| <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>S</kbd> | Start monitoring, or pause / resume when running |
| <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>X</kbd> | Stop monitoring |
| <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>R</kbd> | Select a monitoring region |
| <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>D</kbd> | Toggle dry-run |
| <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Esc</kbd> | **Emergency stop** (cancels pending clicks immediately) |

On macOS "Ctrl" is the Control (⌃) key. All shortcuts can be changed in **Settings → Shortcuts**; each shows
whether it was registered. If another application already owns a combination, ScreenWatcher says so on the
dashboard instead of failing silently.

## Safety features

- **Dry-run by default** for new and imported profiles; turning it off requires confirmation, and requires the
  Accessibility permission on macOS.
- **Emergency stop** — shortcut, header button and tray menu; it latches, cancels any pending/delayed click and
  stops all threads without waiting for OCR to finish.
- **Corner failsafe** — moving the pointer into any screen corner stops monitoring (checked by a separate
  watchdog thread every 100 ms).
- **Rate limits** — maximum clicks per second and per session (the session limit stops monitoring).
- **Click-storm protection** — if the rate limit is hit repeatedly, monitoring pauses.
- **Confinement** — clicks outside the monitored area or off-screen are refused.
- **Target validation** — in window mode the click point must belong to the target window (not an overlapping
  window); the target is re-captured and re-recognised before clicking when the frame is stale or the window
  moved.
- **Self-protection** — ScreenWatcher's own windows are masked from capture and never clicked.
- Stop and pause cancel pending clicks; the mouse is restored after each click (per rule); monitoring is never
  auto-resumed after a restart; automated tests never move the real mouse.

## OCR engines and preprocessing

| Engine | Platforms | Notes |
|---|---|---|
| **Apple Vision** | macOS 10.15+ | Default on macOS. Per-word bounding boxes, ~100–250 ms per full Retina frame. *Accurate* mode is better for small text; *language correction* helps prose but can "correct" codes and IDs, so it is off by default. |
| **Tesseract 5** | macOS, Windows | Default on Windows. Sparse-text layout (PSM 11) suits UIs. Benefits from grayscale and automatic background detection. |

*Automatic* picks Apple Vision when available, otherwise Tesseract.

Preprocessing (Settings → Recognition) is applied only when enabled: grayscale, CLAHE contrast, upscaling
(1.5×–3× helps tiny text), adaptive thresholding, denoising, and background handling (automatic inversion for
light text on dark backgrounds). Bounding boxes are always mapped back to original frame coordinates.

## Performance and tuning

- **Scan interval**: 50 / 100 / 250 / 500 / 1000 ms presets or any custom value ≥ 20 ms. The interval is the
  *request* rate; actual rates are measured and shown on the dashboard.
- **Change detection** compares a downscaled thumbnail of each frame and skips OCR when nothing changed; on a
  static screen >90% of frames typically skip OCR. With *re-read only the changed region*, small changes are
  OCR'd as a crop and merged with cached words. A periodic full re-scan (default 5 s) guards against drift.
- **Capture resolution**: *Native* captures Retina displays at full pixel density (sharper OCR); *Nominal* is
  one pixel per point (4× fewer pixels, faster).
- **Smaller targets are faster**: monitoring a window or region instead of a whole display reduces OCR time
  roughly in proportion to its area.
- Measured on an Apple Silicon MacBook Pro (Retina, 2×), Apple Vision accurate mode: ~110–250 ms OCR for a
  full display, 18 ms capture for a 560×290-point window, 50–130 ms frame-to-click latency for a window.

## Profiles, settings and data locations

| | macOS | Windows |
|---|---|---|
| Data folder | `~/Library/Application Support/ScreenWatcher` | `%APPDATA%\ScreenWatcher` |
| Profiles | `<data>/profiles/<id>.json` | same |
| Settings | `<data>/settings.json` | same |
| Logs (JSON lines, rotated 3 × 2 MB) | `<data>/logs/screenwatcher.log` | same |
| Templates | `<data>/templates/` | same |

Set `SCREENWATCHER_DATA_DIR` to use another folder (the test suite does this).

- Files are written atomically (temporary file + fsync + rename), so a crash never leaves a half-written profile.
- Profiles carry a `schema_version`; older versions are migrated on load (the original is rewritten in the new
  format), files from a newer ScreenWatcher are refused rather than mangled, and invalid files are moved aside
  as `*.corrupt-<timestamp>.json` with a warning on the dashboard.
- Imported profiles get a fresh id, a unique name and **dry-run forced on**.
- The application never writes screenshots to disk; OCR results live only in memory.

## Architecture

```
src/screenwatcher/
├── application.py         entry point, CLI flags, single-instance lock, composition root
├── models/                Pydantic models: KeywordRule, Profile (schema v2), AppSettings, detections
├── core/
│   ├── coordinates.py     Rect/Point, FrameGeometry (pixels ↔ desktop), monitors, Qt screen spaces
│   ├── monitor.py         MonitorEngine: capture / recognition / action / watchdog threads, state machine
│   ├── detection.py       change detection, ROI OCR, result cache, self-window masking
│   ├── matching.py        line grouping, exact / contains / regex / fuzzy phrase matching
│   ├── triggers.py        per-rule appearance hysteresis, cooldowns, trigger modes
│   ├── automation.py      ClickExecutor: every pre-click safety check, revalidation, mouse restore
│   ├── safety.py          emergency latch, rate limiter, storm guard, exclusion zones
│   └── events.py, stats.py   thread-safe event bus, measured statistics
├── capture/               Quartz (full Retina) and MSS backends; display, window and region sources
├── ocr/                   Apple Vision, Tesseract, template matching, preprocessing
├── platform/              macOS (Quartz/CGEvent/Carbon/AX) and Windows (Win32/DWM/SendInput/RegisterHotKey)
├── services/              profiles, settings, migrations, shortcuts, permissions, diagnostics
└── ui/                    PySide6 GUI: main window, pages, rule editor, region selector, tray, themes
```

**Coordinate spaces.** *Desktop* coordinates are points on macOS and physical pixels on Windows (per-monitor DPI
aware); *frame* coordinates are pixels of a captured image. Each `Frame` carries its desktop region and pixel
size, so the scale is measured from the actual capture rather than assumed — Retina, scaled resolutions and
mixed-DPI monitors all map correctly. Qt's logical coordinates are converted per screen in `ui/screens.py`.

**Threads.** The capture thread produces frames only when the recogniser is ready (a single-slot mailbox drops
stale frames); the recognition thread runs OCR and the trigger state machine; the action thread executes at most
one click per frame and is cancellable at every step; the watchdog enforces the corner failsafe. The Qt UI thread
only receives events through a queued signal bridge.

## Development

```bash
source .venv/bin/activate
ruff check . && ruff format --check .   # lint + formatting
pytest                                  # full suite (offscreen, fake desktop)
python -m screenwatcher --debug
```

Code style: Ruff (line length 110, Python 3.12 target). Every module is typed; there are no placeholder
implementations.

## Testing

```bash
pytest                       # everything
pytest -m "not integration"  # skip real-OCR integration tests
pytest -m gui                # GUI tests only (pytest-qt, offscreen)
pytest tests/unit/test_monitor_engine.py -q
```

- **Unit tests** cover matching (exact/contains/regex/fuzzy, phrases across boxes, punctuation, confidence),
  coordinates (Retina scale, negative and mixed-DPI monitors, corners), trigger hysteresis and every trigger
  mode, rate limiting and storm protection, the click executor's safety checks, the detection pipeline
  (change detection, ROI growth, masking), the threaded engine (lifecycle, stop/emergency during OCR, pending
  click cancellation, failsafe, session limits, window tracking), persistence (atomic writes, migration,
  quarantine, import/export), shortcut parsing and registration failures.
- **Integration tests** run Apple Vision and Tesseract on synthetic screenshots (light, dark, 2× Retina) in
  `tests/fixtures/` and check that match centres fall inside the known text boxes.
- **GUI tests** drive the real main window offscreen: pages, themes, dry-run confirmation, rule CRUD, activity
  log export, settings, shortcuts, profiles, tray menu and exclusion zones.
- The desktop is always faked: `tests/fakes.py` provides a fake platform, mouse, hot-key backend and a
  "coordinate screen" whose pixels encode their own position, so tests can verify exactly which area was
  captured. **No test captures the real screen or moves the real mouse.**

Regenerate fixtures with `python tests/fixtures/generate_fixtures.py`.

## Building executables

### macOS

```bash
scripts/build_macos.sh          # → dist/ScreenWatcher.app (ad-hoc signed, self-tested)
scripts/build_macos.sh --dmg    # also dist/ScreenWatcher-<version>.dmg
```

The script creates `.venv` if needed, installs dependencies, builds with PyInstaller
(`packaging/screenwatcher.spec`), signs ad hoc (required on Apple Silicon), verifies the signature and runs the
bundle's `--self-test`. For distribution, sign with a Developer ID and notarise.

### Windows

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 -BundleTesseract -Zip
# → dist\ScreenWatcher\ScreenWatcher.exe  (+ dist\ScreenWatcher-<version>-windows.zip)
```

`-BundleTesseract` copies an installed Tesseract (default `C:\Program Files\Tesseract-OCR`) into the bundle so
end users need nothing else; ScreenWatcher prefers the bundled copy at run time.

### Bundling Tesseract

Tesseract is Apache-2.0 licensed and can be redistributed. The spec bundles it when
`SCREENWATCHER_BUNDLE_TESSERACT=<dir>` is set (the directory must contain the executable and `tessdata/`).
On macOS this is rarely worthwhile — Apple Vision is built in and Homebrew's Tesseract links against many
dylibs — so macOS builds use Vision by default and Tesseract only if installed. On Windows the UB-Mannheim build
is self-contained and is the one the build script bundles.

Icons are generated by `scripts/generate_icons.py` (`packaging/ScreenWatcher.icns`, `.ico`, tray icons).
Third-party licences are listed in `packaging/THIRD_PARTY_NOTICES.md`.

### Publishing a release

1. Set the new version in `pyproject.toml` and `src/screenwatcher/__init__.py`, and merge that to `main`.
2. Tag the merge commit on `main` and push the tag:

   ```bash
   git tag -a v1.2.3 -m "ScreenWatcher 1.2.3"
   git push origin v1.2.3
   ```

`.github/workflows/release.yml` then runs the whole CI workflow on the tag. If everything passes, it creates
the GitHub Release with three files: the macOS and Windows zips and `SHA256SUMS.txt`. The release notes come from
`.github/release-notes.md`, followed by GitHub's list of merged pull requests. The release fails if the tag
doesn't match the version in both files.

### Continuous integration

`.github/workflows/ci.yml` runs lint, formatting and the full test suite on `macos-15` (Apple Silicon) and
`windows-latest` with Python 3.12 and 3.13, then builds and uploads the macOS app and the Windows executable.
GitHub's macOS runners are often short of capacity, so `.github/workflows/retry-unassigned.yml` re-runs any CI or
release job that was never assigned a runner, up to three times.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "Screen Recording permission is not granted" / captures are black or show only wallpaper | Grant Screen Recording, then **restart** ScreenWatcher (or the terminal when running from source). |
| Dry-run works but live clicks do nothing (macOS) | Grant Accessibility. Rebuilt apps need re-approval. |
| "target window is covered at the click point" | Another window overlaps the target; bring the target to the front or monitor a region instead. |
| "Windows blocks input into elevated applications…" | The target runs as administrator; see [Windows notes](#windows-notes). |
| A shortcut shows "✗ failed" | Another application owns it — choose a different combination in Settings → Shortcuts. |
| Keywords are not detected | Use *Test OCR now*; lower the minimum confidence, enable fuzzy matching, try upscaling for small text, or switch engine. |
| High CPU | Increase the scan interval, keep change detection on, monitor a smaller region, or use *Nominal* capture resolution. |
| Tesseract not found | Install it (see above) or set the path in Settings → Recognition, then click *Detect*. |
| Anything else | Run `screenwatcher --self-test`, enable debug mode, and check the log folder (Settings → Application → Open log folder). |

## Known limitations

- **Windows clicking has not been verified on a physical machine** — the test suite and packaged build pass in
  Windows CI, but real clicks and mixed-DPI monitors are untested; see
  [verification status](#platform-support-and-verification-status).
- Protected content (DRM video, secure text fields, windows excluded from capture) is invisible to ScreenWatcher
  by design.
- Window mode on macOS targets standard, floating and panel windows; system UI (menu bar, Dock, Control Centre,
  notification banners) cannot be selected as a target.
- OCR accuracy depends on text size and contrast; very small (<9 px) or stylised text may need upscaling,
  templates, or fuzzy matching.
- Global shortcuts that another application already owns cannot be registered (reported, never silent).
- Linux is not a supported platform.

## License

Apache License 2.0 — see [LICENSE](LICENSE). Third-party components and their licences:
[packaging/THIRD_PARTY_NOTICES.md](packaging/THIRD_PARTY_NOTICES.md).

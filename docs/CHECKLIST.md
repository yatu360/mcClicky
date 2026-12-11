# Implementation checklist

Status of every requirement in the ScreenWatcher specification. **Verified** means it was exercised by the
automated test suite or by a manual run *on the platform named*. Windows verification comes from GitHub Actions
(`windows-latest`, Python 3.12 and 3.13): tests and the packaged build, but no real clicks — automated tests
never click real applications, and no physical Windows machine was available.

Legend: ✅ done and verified on macOS · 🟡 implemented, not verified on that platform · ❌ not done

## Platform and stack

| Requirement | Status | Where / evidence |
|---|---|---|
| Python 3.12+, PySide6, MSS, OpenCV, NumPy, Pydantic, Pytest, PyInstaller, Ruff, `pyproject.toml` | ✅ | `pyproject.toml`; suite run on Python 3.14 |
| Tesseract via pytesseract | ✅ | `ocr/tesseract.py`; integration tests |
| Apple Vision OCR investigated and implemented | ✅ | `ocr/apple_vision.py`; integration tests, end-to-end run |
| macOS (Apple Silicon) | ✅ | macOS 26, arm64 |
| macOS (Intel) | 🟡 | same code path, not run |
| Windows 10/11 | ✅ CI · 🟡 real clicks | `platform/windows*.py`; full suite + Win32 platform tests pass in CI; real clicks untested |
| Fully local, no cloud services | ✅ | no network code |

## Monitoring modes

| Requirement | Status | Where / evidence |
|---|---|---|
| Entire screen / any display | ✅ | `capture/region.py` `DisplaySource`; engine tests |
| Application window, tracking moves/resizes | ✅ | `capture/window.py`; `test_services.py`; real end-to-end run |
| Pause while minimised/closed, re-attach | ✅ | `WindowSource` states; tests |
| Never click an overlapping application | ✅ | `ClickExecutor._check_point` hit-test; tests |
| Always-on-top (floating) windows selectable on macOS | ✅ | `MAX_APP_WINDOW_LAYER`; end-to-end run |
| Custom region with transparent overlay | ✅ | `ui/region_selector.py` |
| Multi-monitor, negative coordinates | ✅ | coordinates + integration tests (negative-origin 2× monitor) |
| Retina / DPI / mixed DPI | ✅ macOS · 🟡 Windows | measured scale in `FrameGeometry`; Retina e2e: click at exact button centre |

## Keyword rules and matching

| Requirement | Status | Where / evidence |
|---|---|---|
| Exact, contains, case on/off, regex | ✅ | `core/matching.py`; `test_matching.py` |
| Fuzzy matching | ✅ | `RuleMatcher` fuzzy windows; tests (Vision + Tesseract) |
| Confidence threshold (global + per rule) | ✅ | tests |
| Enabled flag, priority, per-rule action & cooldown | ✅ | `models/keyword.py`; engine tests |
| Multi-word phrases across OCR boxes on one line | ✅ | `group_lines`; tests |
| Image template matching engine | ✅ | `ocr/template_matching.py`; tests incl. scale correction |

## Preprocessing

| Requirement | Status | Where / evidence |
|---|---|---|
| Grayscale, contrast, upscale, adaptive threshold, denoise | ✅ | `ocr/preprocessing.py`; `test_preprocessing.py` |
| Dark / light background handling | ✅ | automatic inversion; dark fixture integration test |

## Clicking and triggers

| Requirement | Status | Where / evidence |
|---|---|---|
| Left / right / double click | ✅ macOS · 🟡 Windows | `MacMouse` real left click verified; `WindowsMouse` (`SendInput`) never executed |
| Offsets, delay, cooldown, mouse restore | ✅ | `ClickExecutor`; tests; e2e mouse restored exactly |
| Once per appearance / continuous / once per session / detection only | ✅ | `core/triggers.py`; tests; e2e once-per-appearance |
| Hysteresis (appear/disappear frames) | ✅ | tests |
| Revalidation before clicking | ✅ | `_revalidate`; tests |
| Dry-run firings do not consume live clicks | ✅ | `rearm_for_live`; tests; e2e |

## Performance

| Requirement | Status | Where / evidence |
|---|---|---|
| 50/100/250/500/1000 ms or custom interval | ✅ | Settings → Performance; GUI test |
| Change detection, ROI processing | ✅ | `core/detection.py`; tests; e2e 90% OCR skipped |
| Bounded queues, stale-frame dropping, no overlapping OCR | ✅ | `LatestFrameSlot`; engine tests |
| Separate threads | ✅ | capture / recognition / action / watchdog |
| Measured (not theoretical) statistics | ✅ | `core/stats.py`; dashboard |

## GUI

| Requirement | Status | Where / evidence |
|---|---|---|
| Dashboard | ✅ | `ui/dashboard.py`; GUI tests; screenshot |
| Keyword rules (CRUD, priority, toggle, editor) | ✅ | `ui/keywords.py`, `ui/rule_editor.py`; GUI tests |
| Monitoring area with live preview, boxes, matches | ✅ | `ui/monitoring.py`, `ui/preview.py`; GUI tests |
| Preview can never become a target | ✅ | exclusion zones + masking; GUI test; e2e masking observed |
| Activity log: filter, clear, CSV/JSON export | ✅ | `ui/activity_log.py`; GUI test |
| Settings | ✅ | `ui/settings.py`; GUI tests |
| Dark and light themes | ✅ | `ui/themes`; GUI test; screenshots |
| No non-functional controls / placeholders / TODOs | ✅ | `grep -rn TODO src` is empty |

## Global shortcuts

| Requirement | Status | Where / evidence |
|---|---|---|
| Ctrl+Shift+S / X / R / D / Esc, configurable | ✅ macOS · 🟡 Windows | Carbon backend: all five defaults registered in the real app; synthetic key press dispatched to the handler in 9 ms. Windows: `RegisterHotKey` registration and conflict reporting pass in CI |
| Registration failures reported to the user | ✅ | dashboard banner, Settings status; GUI test |

## Safety

| Requirement | Status | Where / evidence |
|---|---|---|
| Dry-run on by default (and on import) | ✅ | models; tests |
| Emergency stop (latched, cancels pending clicks) | ✅ | tests; e2e stop in 97 ms |
| Corner failsafe | ✅ | watchdog thread; tests |
| Max clicks per second / per session | ✅ | `ClickRateLimiter`; tests |
| Confine clicks to target, validate target window | ✅ | tests |
| Cancel pending clicks on stop / pause | ✅ | tests |
| Permission validation | ✅ | `services/permissions.py`; tests; permissions dialog |
| Graceful shutdown | ✅ | non-blocking stop + reaper; `controller.shutdown` |
| Rapid-click loop protection | ✅ | `StormGuard`; tests |
| Never auto-resume after restart | ✅ | GUI test `never_auto_starts` |
| Never bypass OS permissions / protected capture | ✅ | uses only public capture APIs; documented |

## Profiles and configuration

| Requirement | Status | Where / evidence |
|---|---|---|
| JSON with schema validation | ✅ | Pydantic models; tests |
| Atomic writes | ✅ | `atomic_write_json`; tests |
| Versioning and migration | ✅ | `services/migrations.py`; tests |
| Create / rename / duplicate / delete / import / export | ✅ | `ProfileManager`; GUI test |
| Platform app-data directory | ✅ | `paths.py` (platformdirs) |

## Tray

| Requirement | Status | Where / evidence |
|---|---|---|
| Open, start, pause, stop, switch profile, dry-run toggle, quit, status indicator | ✅ | `ui/tray.py`; GUI test |

## Deliverables

| Requirement | Status | Where / evidence |
|---|---|---|
| Automated tests with synthetic screenshots and mocked mouse | ✅ | `tests/` (unit, integration, GUI) |
| GitHub Actions for Windows and macOS | ✅ | `.github/workflows/ci.yml`: all 6 jobs green (tests on both OSes × Python 3.12/3.13, both builds) |
| PyInstaller `.app` | ✅ | `dist/ScreenWatcher.app` via `scripts/build_macos.sh`: strict signature verification, `--self-test` PASS, launched for real and quit gracefully |
| PyInstaller `.exe` | ✅ CI | `scripts/build_windows.ps1 -BundleTesseract -Zip` in CI: `--self-test` PASS using the bundled Tesseract; uploaded as an artifact |
| Build scripts, icon | ✅ | `scripts/`, `packaging/` |
| Tesseract bundling investigated | ✅ | README "Bundling Tesseract"; spec support |
| macOS permission guidance | ✅ | README; in-app permissions dialog |
| Comprehensive README | ✅ | `README.md` |

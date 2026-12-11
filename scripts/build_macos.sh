#!/usr/bin/env bash
# Build ScreenWatcher.app for macOS (arm64 or x86_64, matching the Python used).
#
# Usage:
#   scripts/build_macos.sh            # build dist/ScreenWatcher.app
#   scripts/build_macos.sh --dmg      # also create dist/ScreenWatcher-<version>.dmg
#
# Environment:
#   PYTHON                          Python 3.12+ interpreter used to create .venv (default: python3)
#   SCREENWATCHER_BUNDLE_TESSERACT  optional Tesseract directory to bundle (see packaging/screenwatcher.spec)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

MAKE_DMG=0
for arg in "$@"; do
  case "$arg" in
    --dmg) MAKE_DMG=1 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "build_macos.sh must run on macOS" >&2
  exit 1
fi

PYTHON="${PYTHON:-python3}"
if [[ ! -x .venv/bin/python ]]; then
  command -v "$PYTHON" >/dev/null || { echo "Python 3.12+ not found (set PYTHON=...)" >&2; exit 1; }
  "$PYTHON" - <<'EOF'
import sys
if sys.version_info < (3, 12):
    raise SystemExit(f"Python 3.12+ is required, found {sys.version.split()[0]}")
EOF
  echo "==> Creating virtual environment (.venv)"
  "$PYTHON" -m venv .venv
fi
VENV_PY="$ROOT/.venv/bin/python"

echo "==> Installing ScreenWatcher and build dependencies"
"$VENV_PY" -m pip install --upgrade pip >/dev/null
"$VENV_PY" -m pip install -e ".[dev]"

if [[ ! -f packaging/ScreenWatcher.icns || ! -f src/screenwatcher/resources/icon.png ]]; then
  echo "==> Generating icons"
  "$VENV_PY" scripts/generate_icons.py
fi

VERSION="$("$VENV_PY" -c 'import screenwatcher; print(screenwatcher.__version__)')"
echo "==> Building ScreenWatcher $VERSION with PyInstaller"
rm -rf build/screenwatcher dist/ScreenWatcher dist/ScreenWatcher.app
"$VENV_PY" -m PyInstaller --noconfirm --clean packaging/screenwatcher.spec

APP="$ROOT/dist/ScreenWatcher.app"
if [[ ! -d "$APP" ]]; then
  echo "Build failed: $APP was not created" >&2
  exit 1
fi

echo "==> Ad-hoc signing (required on Apple Silicon; use a Developer ID for distribution)"
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"

echo "==> Verifying the bundle starts (self-test, 120 s timeout)"
"$APP/Contents/MacOS/ScreenWatcher" --self-test &
SELF_TEST_PID=$!
for _ in $(seq 1 120); do
  kill -0 "$SELF_TEST_PID" 2>/dev/null || break
  sleep 1
done
if kill -0 "$SELF_TEST_PID" 2>/dev/null; then
  kill "$SELF_TEST_PID" 2>/dev/null || true
  echo "warning: self-test did not finish within 120 s" >&2
elif ! wait "$SELF_TEST_PID"; then
  echo "warning: self-test reported problems (see output above)" >&2
fi

if [[ "$MAKE_DMG" == 1 ]]; then
  DMG="$ROOT/dist/ScreenWatcher-$VERSION.dmg"
  STAGING="$(mktemp -d)"
  trap 'rm -rf "$STAGING"' EXIT
  cp -R "$APP" "$STAGING/"
  ln -s /Applications "$STAGING/Applications"
  rm -f "$DMG"
  hdiutil create -volname "ScreenWatcher $VERSION" -srcfolder "$STAGING" -ov -format UDZO "$DMG" >/dev/null
  echo "Disk image: $DMG"
fi

SIZE="$(du -sh "$APP" | cut -f1)"
echo
echo "Built: $APP ($SIZE)"
echo "First launch: grant Screen Recording and Accessibility in System Settings → Privacy & Security."
echo "Rebuilt (re-signed) apps may need those permissions re-approved."

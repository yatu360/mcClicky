#!/usr/bin/env bash
# Install the Tesseract OCR engine on macOS with Homebrew.
#
# Usage:
#   scripts/install_tesseract_macos.sh              # English (+ OSD) language data
#   scripts/install_tesseract_macos.sh --all-langs  # also install tesseract-lang (~600 MB)
#
# ScreenWatcher's default OCR engine on macOS is Apple Vision, which needs no
# installation; Tesseract is optional.
set -euo pipefail

ALL_LANGS=0
for arg in "$@"; do
  case "$arg" in
    --all-langs) ALL_LANGS=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "This script is for macOS. On Windows use scripts/install_tesseract_windows.ps1." >&2
  exit 1
fi

if ! command -v brew >/dev/null 2>&1; then
  for candidate in /opt/homebrew/bin/brew /usr/local/bin/brew; do
    if [[ -x "$candidate" ]]; then
      eval "$("$candidate" shellenv)"
      break
    fi
  done
fi
if ! command -v brew >/dev/null 2>&1; then
  cat >&2 <<'EOF'
Homebrew is not installed. Install it from https://brew.sh, then re-run this script:
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
EOF
  exit 1
fi

if brew list --formula tesseract >/dev/null 2>&1; then
  echo "==> Tesseract already installed; upgrading if needed"
  brew upgrade tesseract || true
else
  echo "==> Installing Tesseract"
  brew install tesseract
fi

if [[ "$ALL_LANGS" == 1 ]]; then
  echo "==> Installing additional language data (tesseract-lang)"
  brew install tesseract-lang
fi

echo
tesseract --version 2>&1 | head -n1
echo "Languages: $(tesseract --list-langs 2>/dev/null | tail -n +2 | tr '\n' ' ')"
echo "ScreenWatcher detects Homebrew's Tesseract automatically (Settings → OCR engine → Tesseract)."

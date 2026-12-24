#!/usr/bin/env bash
# Set up a ScreenWatcher development environment on macOS (or Linux for non-GUI work).
#
# Usage: scripts/setup_dev.sh        (PYTHON=/path/to/python3.12 to choose the interpreter)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-python3}"
command -v "$PYTHON" >/dev/null || { echo "Python 3.12+ not found (set PYTHON=...)" >&2; exit 1; }
"$PYTHON" - <<'EOF'
import sys
if sys.version_info < (3, 12):
    raise SystemExit(f"Python 3.12+ is required, found {sys.version.split()[0]}")
EOF

if [[ ! -x .venv/bin/python ]]; then
  echo "==> Creating virtual environment (.venv)"
  "$PYTHON" -m venv .venv
fi

echo "==> Installing ScreenWatcher in editable mode with development extras"
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e ".[dev]"

if command -v tesseract >/dev/null 2>&1 || [[ -x /opt/homebrew/bin/tesseract || -x /usr/local/bin/tesseract ]]; then
  echo "==> Tesseract found: $(tesseract --version 2>&1 | head -n1 || true)"
else
  echo "==> Tesseract not found."
  if [[ "$(uname -s)" == "Darwin" ]]; then
    echo "    Apple Vision OCR works without it. For the Tesseract engine and its tests run:"
    echo "      scripts/install_tesseract_macos.sh"
  else
    echo "    Install it with your package manager, e.g. sudo apt install tesseract-ocr"
  fi
fi

cat <<'EOF'

Development environment ready.
  Run the app:      .venv/bin/python -m screenwatcher
  Run tests:        .venv/bin/python -m pytest
  Lint / format:    .venv/bin/ruff check . && .venv/bin/ruff format .
  Build the app:    scripts/build_macos.sh
EOF

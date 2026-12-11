# Third-party notices

ScreenWatcher is licensed under the Apache License 2.0 (see `LICENSE`). The
packaged application (`ScreenWatcher.app` / `ScreenWatcher.exe`) bundles the
following third-party components, each under its own license.

| Component | Used for | License |
|---|---|---|
| [Qt 6](https://www.qt.io/) via [PySide6](https://pypi.org/project/PySide6/) (Qt for Python) | Desktop GUI (QtCore, QtGui, QtWidgets and their plugins) | GNU LGPL v3 |
| [OpenCV](https://opencv.org/) (`opencv-python-headless`) | Image preprocessing, change detection, template matching | Apache License 2.0 |
| [NumPy](https://numpy.org/) | Image buffers | BSD 3-Clause |
| [python-mss](https://github.com/BoboTiG/python-mss) | Cross-platform screen capture | MIT |
| [pydantic](https://github.com/pydantic/pydantic) / pydantic-core | Configuration validation | MIT |
| [platformdirs](https://github.com/tox-dev/platformdirs) | Per-user data directories | MIT |
| [pytesseract](https://github.com/madmaze/pytesseract) | Tesseract wrapper | Apache License 2.0 |
| [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) and its language data (`tessdata`) — *only when bundled* (`SCREENWATCHER_BUNDLE_TESSERACT` / `build_windows.ps1 -BundleTesseract`) | OCR engine | Apache License 2.0 |
| Leptonica and the image libraries shipped with the UB Mannheim Tesseract build — *only when Tesseract is bundled* | Tesseract dependencies | BSD 2-Clause (Leptonica) and their respective permissive licenses |
| [PyObjC](https://github.com/ronaldoussoren/pyobjc) (`pyobjc-core`, Cocoa, Quartz, Vision, CoreML, ApplicationServices wrappers) — macOS only | Apple Vision OCR, Quartz capture, mouse events | MIT |
| [CPython](https://www.python.org/) runtime | Interpreter | Python Software Foundation License |
| [PyInstaller](https://pyinstaller.org/) bootloader | Executable launcher | GPL v2 with a bootloader exception that allows distributing bundled applications under any license |

Apple's Vision, Quartz/CoreGraphics and Carbon frameworks are system components
of macOS and are not redistributed.

## LGPL compliance for Qt / PySide6

Qt and PySide6 are used under the GNU Lesser General Public License v3. The
application is built in PyInstaller's **onedir** mode, so the Qt and PySide6
shared libraries stay separate, unmodified files inside the bundle:

* macOS: `ScreenWatcher.app/Contents/Frameworks/PySide6/` (Qt frameworks and plugins)
* Windows: `ScreenWatcher\_internal\PySide6\` (`Qt6*.dll`, `pyside6*.dll`, plugins)

Users can therefore replace these libraries with their own modified,
ABI-compatible builds (relinking in the sense of LGPL v3 §4(d)(1)). ScreenWatcher
does not statically link Qt or modify the Qt sources. The complete source code
of ScreenWatcher is available in this repository and the build is reproducible
with `scripts/build_macos.sh` or `scripts/build_windows.ps1`. Qt's source code is
available from <https://download.qt.io/official_releases/qt/> and PySide6's from
<https://code.qt.io/cgit/pyside/pyside-setup.git/>.

On macOS, replacing bundled libraries invalidates the code signature; re-sign
the bundle afterwards (for example `codesign --force --deep --sign - ScreenWatcher.app`).

## License texts

The bundle includes ScreenWatcher's `LICENSE`, this notice file, and the
distribution metadata (`*.dist-info`, including the license files each package
ships) of the bundled Python packages. All license texts are also available at
the project URLs listed above.

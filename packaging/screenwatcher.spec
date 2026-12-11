# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build specification for ScreenWatcher.

Build from the repository root:

    pyinstaller --noconfirm --clean packaging/screenwatcher.spec

Outputs (onedir layout, which keeps Qt's LGPL libraries replaceable):

* macOS:   dist/ScreenWatcher.app
* Windows: dist/ScreenWatcher/ScreenWatcher.exe

Set ``SCREENWATCHER_BUNDLE_TESSERACT`` to a Tesseract installation directory
(the folder containing ``tesseract(.exe)`` and ``tessdata``) to ship Tesseract
inside the bundle as ``tesseract/``; ScreenWatcher looks there first.
"""

import os
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = Path(SPECPATH).resolve().parent  # noqa: F821 - SPECPATH is injected by PyInstaller
SRC = ROOT / "src"
PACKAGING = ROOT / "packaging"
RESOURCES = SRC / "screenwatcher" / "resources"
APP_NAME = "ScreenWatcher"
VERSION = "1.0.0"
IS_MAC = sys.platform == "darwin"
IS_WINDOWS = sys.platform == "win32"

sys.path.insert(0, str(SRC))


def _platform_filter(name: str) -> bool:
    """Keep only the modules that can be imported on the build platform."""
    if not IS_WINDOWS and (name.endswith(".windows") or name.endswith(".windows_hotkeys")):
        return False
    if not IS_MAC and (name.endswith(".macos") or name.endswith(".macos_hotkeys") or name.endswith(".apple_vision")):
        return False
    return True


hiddenimports = collect_submodules("screenwatcher", filter=_platform_filter)
hiddenimports += ["pytesseract", "screenwatcher.ocr.tesseract"]
if IS_MAC:
    hiddenimports += [
        "screenwatcher.platform.macos",
        "screenwatcher.platform.macos_hotkeys",
        "screenwatcher.ocr.apple_vision",
        "objc",
        "Foundation",
        "CoreFoundation",
        "CoreML",
    ]
    for framework in ("Vision", "Quartz", "ApplicationServices", "HIServices"):
        hiddenimports += collect_submodules(framework)
if IS_WINDOWS:
    hiddenimports += ["screenwatcher.platform.windows", "screenwatcher.platform.windows_hotkeys"]

datas = [
    (str(RESOURCES), "screenwatcher/resources"),
    (str(ROOT / "LICENSE"), "."),
    (str(PACKAGING / "THIRD_PARTY_NOTICES.md"), "."),
]

# Ship each bundled package's metadata (including its license files) for compliance.
LICENSED_DISTRIBUTIONS = [
    "PySide6_Essentials",
    "shiboken6",
    "opencv-python-headless",
    "numpy",
    "mss",
    "pydantic",
    "pydantic_core",
    "platformdirs",
    "pytesseract",
]
if IS_MAC:
    LICENSED_DISTRIBUTIONS += [
        "pyobjc-core",
        "pyobjc-framework-Cocoa",
        "pyobjc-framework-Quartz",
        "pyobjc-framework-Vision",
        "pyobjc-framework-CoreML",
        "pyobjc-framework-ApplicationServices",
    ]
for distribution in LICENSED_DISTRIBUTIONS:
    try:
        datas += copy_metadata(distribution)
    except Exception as exc:  # noqa: BLE001 - a missing optional distribution must not break the build
        print(f"note: metadata for {distribution} not collected ({exc})")

excludes = [
    # GUI toolkits and heavy libraries ScreenWatcher never uses.
    "tkinter",
    "_tkinter",
    "matplotlib",
    "IPython",
    "pytest",
    "PyQt5",
    "PyQt6",
    # Qt modules outside QtCore / QtGui / QtWidgets.
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQml",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSerialBus",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtUiTools",
    "PySide6.QtHelp",
    "PySide6.QtSpatialAudio",
    "PySide6.QtTextToSpeech",
    "PySide6.QtHttpServer",
]

a = Analysis(  # noqa: F821
    [str(PACKAGING / "entry.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# Qt plugins drag in QML/Quick (virtual keyboard input context) and QtPdf (PDF image
# format) even though ScreenWatcher only uses QtCore/QtGui/QtWidgets. Drop those
# libraries together with the plugins that load them; Qt skips missing plugins.
_UNUSED_QT_LIBS = re.compile(
    r"(^|/)(lib)?Qt6?(Qml|QmlMeta|QmlModels|QmlWorkerScript|Quick|QuickControls2|QuickTemplates2|QuickWidgets"
    r"|Pdf|PdfWidgets|VirtualKeyboard|VirtualKeyboardQml|WebEngine\w*|WebChannel|3D\w*)(\.framework/|\.dll$|\.so)",
    re.IGNORECASE,
)
_UNUSED_QT_PLUGINS = re.compile(
    r"plugins/(platforminputcontexts/[^/]*virtualkeyboard|imageformats/(lib)?qpdf|qmltooling/)", re.IGNORECASE
)


def _keep(entry) -> bool:  # noqa: ANN001 - PyInstaller TOC tuple
    # Check the source too: on macOS PyInstaller adds top-level SYMLINK entries such as
    # ("QtQml", "PySide6/Qt/lib/QtQml.framework/Versions/A/QtQml", "SYMLINK"); keeping them after the
    # framework is dropped leaves dangling links that make `codesign --verify --strict` fail.
    paths = (str(entry[0]).replace("\\", "/"), str(entry[1] or "").replace("\\", "/"))
    return not any(_UNUSED_QT_LIBS.search(p) or _UNUSED_QT_PLUGINS.search(p) for p in paths)


_before = len(a.binaries) + len(a.datas)
a.binaries = [entry for entry in a.binaries if _keep(entry)]
a.datas = [entry for entry in a.datas if _keep(entry)]
print(f"Pruned {_before - len(a.binaries) - len(a.datas)} unused Qt files")

pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX corrupts Qt plugins and triggers antivirus false positives
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(PACKAGING / ("ScreenWatcher.icns" if IS_MAC else "ScreenWatcher.ico")),
    version=str(PACKAGING / "version_info.txt") if IS_WINDOWS else None,
)

extra_trees = []
tesseract_dir = os.environ.get("SCREENWATCHER_BUNDLE_TESSERACT", "").strip()
if tesseract_dir:
    tess_path = Path(tesseract_dir).expanduser()
    executable = tess_path / ("tesseract.exe" if IS_WINDOWS else "tesseract")
    if not executable.is_file():
        raise SystemExit(f"SCREENWATCHER_BUNDLE_TESSERACT={tess_path} does not contain {executable.name}")
    if not (tess_path / "tessdata").is_dir():
        raise SystemExit(f"SCREENWATCHER_BUNDLE_TESSERACT={tess_path} has no tessdata directory")
    print(f"Bundling Tesseract from {tess_path}")
    extra_trees.append(Tree(str(tess_path), prefix="tesseract", excludes=["*.html", "doc", "*.log"]))  # noqa: F821

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    *extra_trees,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)

if IS_MAC:
    app = BUNDLE(  # noqa: F821
        coll,
        name=f"{APP_NAME}.app",
        icon=str(PACKAGING / "ScreenWatcher.icns"),
        bundle_identifier="io.github.screenwatcher",
        version=VERSION,
        info_plist={
            "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            "LSApplicationCategoryType": "public.app-category.utilities",
            "NSHumanReadableCopyright": "Copyright © 2026 ScreenWatcher contributors. Apache License 2.0.",
            "NSRequiresAquaSystemAppearance": False,
        },
    )

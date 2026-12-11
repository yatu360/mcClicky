"""Dark and light themes: a palette plus a stylesheet generated from it."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

from screenwatcher.models.configuration import Theme


@dataclass(frozen=True, slots=True)
class Palette:
    name: str
    bg: str
    surface: str
    surface_alt: str
    border: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    accent_text: str
    success: str
    warning: str
    danger: str
    info: str
    selection: str

    @property
    def is_dark(self) -> bool:
        return self.name == "dark"


DARK = Palette(
    name="dark",
    bg="#0f1115",
    surface="#171a21",
    surface_alt="#1f232c",
    border="#2b303c",
    text="#e7e9ef",
    muted="#959eae",
    accent="#7c5cff",
    accent_hover="#9277ff",
    accent_text="#ffffff",
    success="#22c55e",
    warning="#f59e0b",
    danger="#ef4444",
    info="#38bdf8",
    selection="#33295e",
)

LIGHT = Palette(
    name="light",
    bg="#f5f6fa",
    surface="#ffffff",
    surface_alt="#eef0f5",
    border="#dde1ea",
    text="#161a23",
    muted="#5d6677",
    accent="#6a46ff",
    accent_hover="#5634f0",
    accent_text="#ffffff",
    success="#16a34a",
    warning="#d97706",
    danger="#dc2626",
    info="#0284c7",
    selection="#e4ddff",
)

_current: Palette = DARK


def current_palette() -> Palette:
    return _current


def system_prefers_dark() -> bool:
    hints = QGuiApplication.styleHints()
    scheme = getattr(hints, "colorScheme", None)
    if scheme is not None:
        try:
            return scheme() == Qt.ColorScheme.Dark
        except Exception:
            pass
    window = QGuiApplication.palette().color(QPalette.ColorRole.Window)
    return window.lightness() < 128


def resolve(theme: Theme) -> Palette:
    if theme is Theme.DARK:
        return DARK
    if theme is Theme.LIGHT:
        return LIGHT
    return DARK if system_prefers_dark() else LIGHT


def stylesheet(p: Palette) -> str:
    # The platform's own fixed-width family (Menlo / SF Mono on macOS, Consolas on Windows): naming a family Qt
    # cannot resolve makes it scan every font alias on startup.
    mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()
    return f"""
* {{ outline: 0; }}
QWidget {{ color: {p.text}; font-size: 13px; }}
QMainWindow, QDialog, #Page, #Sidebar, QStackedWidget > QWidget {{ background: {p.bg}; }}
#Card QStackedWidget > QWidget {{ background: transparent; }}
QToolTip {{ background: {p.surface_alt}; color: {p.text}; border: 1px solid {p.border}; padding: 6px; border-radius: 6px; }}
#Sidebar {{ border-right: 1px solid {p.border}; }}
#Sidebar QListWidget {{ background: transparent; border: none; padding: 6px; }}
#Sidebar QListWidget::item {{ padding: 9px 12px; margin: 2px 0; border-radius: 8px; color: {p.muted}; }}
#Sidebar QListWidget::item:hover {{ background: {p.surface_alt}; color: {p.text}; }}
#Sidebar QListWidget::item:selected {{ background: {p.selection}; color: {p.text}; font-weight: 600; }}
#Brand {{ font-size: 16px; font-weight: 700; padding: 18px 16px 8px 16px; }}
#BrandSub {{ color: {p.muted}; font-size: 11px; padding: 0 16px 12px 16px; }}
#Header {{ background: {p.surface}; border-bottom: 1px solid {p.border}; }}
#Card, QGroupBox {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px; }}
QGroupBox {{ margin-top: 14px; padding: 14px 12px 12px 12px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; top: 0px; padding: 0 4px; color: {p.muted}; }}
QLabel[role="title"] {{ font-size: 20px; font-weight: 700; }}
QLabel[role="subtitle"], QLabel[role="muted"] {{ color: {p.muted}; }}
QLabel[role="h2"] {{ font-size: 14px; font-weight: 650; }}
QLabel[role="statvalue"] {{ font-size: 20px; font-weight: 700; }}
QLabel[role="statlabel"] {{ color: {p.muted}; font-size: 11px; text-transform: uppercase; }}
QLabel[role="mono"] {{ font-family: "{mono}"; }}
QPushButton {{ background: {p.surface_alt}; border: 1px solid {p.border}; border-radius: 8px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {p.accent}; }}
QPushButton:pressed {{ background: {p.selection}; }}
QPushButton:disabled {{ color: {p.muted}; background: {p.surface}; border-color: {p.border}; }}
QPushButton[variant="primary"] {{ background: {p.accent}; color: {p.accent_text}; border: 1px solid {p.accent}; font-weight: 600; }}
QPushButton[variant="primary"]:hover {{ background: {p.accent_hover}; }}
QPushButton[variant="primary"]:disabled {{ background: {p.surface_alt}; color: {p.muted}; border-color: {p.border}; }}
QPushButton[variant="danger"] {{ background: {p.danger}; color: white; border: 1px solid {p.danger}; font-weight: 700; }}
QPushButton[variant="danger"]:hover {{ background: #f87171; }}
QPushButton[variant="ghost"] {{ background: transparent; border: 1px solid transparent; color: {p.muted}; }}
QPushButton[variant="ghost"]:hover {{ color: {p.text}; border-color: {p.border}; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 4px 8px; }}
QToolButton:hover {{ background: {p.surface_alt}; border-color: {p.border}; }}
QToolButton::menu-indicator {{ image: none; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {p.surface_alt}; border: 1px solid {p.border}; border-radius: 7px; padding: 5px 8px;
    selection-background-color: {p.accent}; selection-color: {p.accent_text};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {p.accent}; }}
QLineEdit[invalid="true"] {{ border-color: {p.danger}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {p.surface}; border: 1px solid {p.border}; selection-background-color: {p.selection}; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; }}
QCheckBox::indicator {{ border: 1px solid {p.border}; border-radius: 4px; background: {p.surface_alt}; }}
QCheckBox::indicator:checked {{ background: {p.accent}; border-color: {p.accent}; }}
QTableView, QListWidget, QTreeView {{
    background: {p.surface}; border: 1px solid {p.border}; border-radius: 10px;
    gridline-color: {p.border}; selection-background-color: {p.selection}; selection-color: {p.text};
    alternate-background-color: {p.surface_alt};
}}
QHeaderView::section {{ background: {p.surface}; color: {p.muted}; border: none; border-bottom: 1px solid {p.border}; padding: 7px 8px; font-weight: 600; }}
QTableCornerButton::section {{ background: {p.surface}; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p.border}; border-radius: 4px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p.border}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QTabWidget::pane {{ border: 1px solid {p.border}; border-radius: 10px; background: {p.surface}; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {p.muted}; padding: 8px 14px; border: none; }}
QTabBar::tab:selected {{ color: {p.text}; border-bottom: 2px solid {p.accent}; }}
QMenu {{ background: {p.surface}; border: 1px solid {p.border}; padding: 4px; border-radius: 8px; }}
QMenu::item {{ padding: 6px 22px; border-radius: 6px; }}
QMenu::item:selected {{ background: {p.selection}; }}
QMenu::separator {{ height: 1px; background: {p.border}; margin: 4px 8px; }}
QStatusBar {{ background: {p.surface}; border-top: 1px solid {p.border}; color: {p.muted}; }}
QSplitter::handle {{ background: {p.border}; }}
QSlider::groove:horizontal {{ height: 4px; background: {p.border}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {p.accent}; width: 14px; margin: -6px 0; border-radius: 7px; }}
#Banner[level="info"] {{ background: {p.surface_alt}; border: 1px solid {p.info}; border-radius: 10px; }}
#Banner[level="warning"] {{ background: {p.surface_alt}; border: 1px solid {p.warning}; border-radius: 10px; }}
#Banner[level="error"] {{ background: {p.surface_alt}; border: 1px solid {p.danger}; border-radius: 10px; }}
#Pill {{ border-radius: 11px; padding: 3px 10px; font-weight: 650; font-size: 12px; }}
"""


def apply_theme(app: QApplication, theme: Theme) -> Palette:
    global _current
    palette = resolve(theme)
    _current = palette
    app.setStyle("Fusion")
    qpal = QPalette()
    roles = {
        QPalette.ColorRole.Window: palette.bg,
        QPalette.ColorRole.WindowText: palette.text,
        QPalette.ColorRole.Base: palette.surface,
        QPalette.ColorRole.AlternateBase: palette.surface_alt,
        QPalette.ColorRole.Text: palette.text,
        QPalette.ColorRole.Button: palette.surface_alt,
        QPalette.ColorRole.ButtonText: palette.text,
        QPalette.ColorRole.Highlight: palette.accent,
        QPalette.ColorRole.HighlightedText: palette.accent_text,
        QPalette.ColorRole.ToolTipBase: palette.surface_alt,
        QPalette.ColorRole.ToolTipText: palette.text,
        QPalette.ColorRole.PlaceholderText: palette.muted,
        QPalette.ColorRole.Link: palette.accent,
    }
    for role, color in roles.items():
        qpal.setColor(role, QColor(color))
    qpal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(palette.muted))
    qpal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(palette.muted))
    app.setPalette(qpal)
    app.setStyleSheet(stylesheet(palette))
    return palette

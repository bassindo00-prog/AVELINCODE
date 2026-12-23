"""Cursor-inspired Dark & Light themes with configurable accent color & density."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette

DARK = {
    "bg": "#141414",
    "bg_alt": "#181818",
    "bg_elev": "#202022",
    "bg_hover": "#2a2a2e",
    "border": "#2a2a2e",
    "text": "#e4e4e7",
    "text_muted": "#8e8e93",
    "accent": "#3b82f6",
    "accent_fg": "#ffffff",
    "green": "#22c55e",
    "yellow": "#eab308",
    "red": "#ef4444",
    "input_bg": "#1b1b1d",
    "selection": "#2563eb",
}

LIGHT = {
    "bg": "#ffffff",
    "bg_alt": "#f6f7f9",
    "bg_elev": "#f0f2f5",
    "bg_hover": "#e5e7eb",
    "border": "#e2e5ea",
    "text": "#18181b",
    "text_muted": "#6b7280",
    "accent": "#2563eb",
    "accent_fg": "#ffffff",
    "green": "#16a34a",
    "yellow": "#ca8a04",
    "red": "#dc2626",
    "input_bg": "#ffffff",
    "selection": "#2563eb",
}


def palette(theme: str, accent: str | None = None) -> dict[str, str]:
    p = dict(LIGHT if theme == "light" else DARK)
    if accent and accent.startswith("#") and len(accent) in (4, 7):
        p["accent"] = accent
    return p


def build_qt_palette(theme: str, accent: str | None = None) -> QPalette:
    c = palette(theme, accent)
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(c["bg_alt"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(c["bg"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(c["bg_alt"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(c["bg_elev"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(c["selection"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(c["text_muted"]))
    return pal


def build_qss(theme: str, font_size: int = 13, accent: str | None = None, density: str = "comfortable") -> str:
    c = palette(theme, accent)
    pad_v = 3 if density == "compact" else 5
    pad_h = 8 if density == "compact" else 12
    tab_pad = "5px 10px" if density == "compact" else "7px 14px"

    return f"""
    QMainWindow, QDialog {{
        background-color: {c['bg_alt']};
        color: {c['text']};
        font-family: "Segoe UI", "Inter", sans-serif;
        font-size: {font_size}px;
    }}
    QWidget {{
        color: {c['text']};
        font-family: "Segoe UI", "Inter", sans-serif;
        font-size: {font_size}px;
    }}
    QMenuBar {{
        background-color: {c['bg_alt']};
        color: {c['text']};
        border-bottom: 1px solid {c['border']};
        padding: 2px 8px;
    }}
    QMenuBar::item {{
        padding: 4px 8px;
        border-radius: 4px;
        background: transparent;
    }}
    QMenuBar::item:selected, QMenu::item:selected {{
        background-color: {c['bg_hover']};
    }}
    QMenu {{
        background-color: {c['bg_elev']};
        border: 1px solid {c['border']};
        border-radius: 6px;
        padding: 4px;
    }}
    QMenu::item {{
        padding: 5px 24px 5px 12px;
        border-radius: 4px;
    }}
    QMenu::separator {{
        height: 1px;
        background: {c['border']};
        margin: 4px 8px;
    }}
    QWidget#HeaderBar {{
        background-color: {c['bg_alt']};
        border-bottom: 1px solid {c['border']};
    }}
    QPushButton#HeaderSearchBtn {{
        background-color: {c['input_bg']};
        color: {c['text_muted']};
        border: 1px solid {c['border']};
        border-radius: 6px;
        padding: 4px 14px;
        text-align: center;
    }}
    QPushButton#HeaderSearchBtn:hover {{
        border-color: {c['accent']};
        color: {c['text']};
    }}
    QToolButton#IconBtn {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: 5px;
        padding: 4px 6px;
        color: {c['text_muted']};
    }}
    QToolButton#IconBtn:hover {{
        background-color: {c['bg_hover']};
        color: {c['text']};
    }}
    QToolButton#IconBtn:checked {{
        background-color: {c['bg_hover']};
        color: {c['accent']};
        border-color: {c['border']};
    }}
    QStatusBar {{
        background-color: {c['bg_alt']};
        border-top: 1px solid {c['border']};
        color: {c['text_muted']};
        font-size: {max(11, font_size - 1)}px;
        min-height: 22px;
    }}
    QSplitter::handle {{
        background-color: {c['border']};
    }}
    QSplitter::handle:horizontal {{ width: 1px; }}
    QSplitter::handle:vertical {{ height: 1px; }}
    QTreeView, QListWidget, QTableWidget, QPlainTextEdit, QTextEdit {{
        background-color: {c['bg']};
        color: {c['text']};
        border: 1px solid {c['border']};
        border-radius: 6px;
        selection-background-color: {c['selection']};
        selection-color: #ffffff;
        outline: none;
    }}
    QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
        background-color: {c['input_bg']};
        color: {c['text']};
        border: 1px solid {c['border']};
        border-radius: 6px;
        padding: {pad_v}px 8px;
        min-height: 22px;
    }}
    QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{
        border-color: {c['accent']};
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 22px;
        border-left: 1px solid {c['border']};
    }}
    QComboBox::down-arrow {{
        width: 0;
        height: 0;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid {c['text_muted']};
    }}
    QComboBox QAbstractItemView {{
        background-color: {c['bg_elev']};
        color: {c['text']};
        border: 1px solid {c['border']};
        selection-background-color: {c['selection']};
    }}
    QPushButton {{
        background-color: {c['bg_elev']};
        color: {c['text']};
        border: 1px solid {c['border']};
        border-radius: 6px;
        padding: {pad_v}px {pad_h}px;
    }}
    QPushButton:hover {{
        background-color: {c['bg_hover']};
    }}
    QPushButton:pressed {{
        background-color: {c['border']};
    }}
    QPushButton[primary="true"] {{
        background-color: {c['accent']};
        color: {c['accent_fg']};
        border-color: {c['accent']};
        font-weight: 600;
    }}
    QPushButton[danger="true"] {{
        background-color: {c['red']};
        color: #ffffff;
        border-color: {c['red']};
        font-weight: 600;
    }}
    QTabWidget::pane {{
        border: none;
        border-top: 1px solid {c['border']};
        background-color: {c['bg']};
    }}
    QTabBar::tab {{
        background-color: transparent;
        color: {c['text_muted']};
        padding: {tab_pad};
        border: none;
        border-bottom: 2px solid transparent;
        margin-right: 2px;
    }}
    QTabBar::tab:selected {{
        color: {c['text']};
        border-bottom: 2px solid {c['accent']};
    }}
    QTabBar::tab:hover {{
        color: {c['text']};
        background-color: {c['bg_hover']};
    }}
    QGroupBox {{
        border: 1px solid {c['border']};
        border-radius: 8px;
        margin-top: 12px;
        padding-top: 14px;
        font-weight: 600;
        background-color: {c['bg_alt']};
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        left: 10px;
        padding: 0 6px;
        color: {c['text']};
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
    }}
    QScrollBar::handle:vertical {{
        background: {c['border']};
        border-radius: 4px;
        min-height: 24px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 8px;
    }}
    QScrollBar::handle:horizontal {{
        background: {c['border']};
        border-radius: 4px;
        min-width: 24px;
    }}
    """

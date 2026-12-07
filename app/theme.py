"""Design tokens and the global Qt stylesheet.

The visual language is deliberately restrained: near-pure black, hairline
separators, one accent, and type doing the hierarchy work.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication

ACCENT_DEFAULT = "#00D6A3"


def _rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def mix(color_a: str, color_b: str, ratio: float) -> str:
    a, b = _rgb(color_a), _rgb(color_b)
    ratio = max(0.0, min(1.0, ratio))
    return "#{:02X}{:02X}{:02X}".format(
        int(a[0] + (b[0] - a[0]) * ratio),
        int(a[1] + (b[1] - a[1]) * ratio),
        int(a[2] + (b[2] - a[2]) * ratio),
    )


def with_alpha(color: str, alpha: float) -> str:
    r, g, b = _rgb(color)
    return f"rgba({r}, {g}, {b}, {int(max(0, min(1, alpha)) * 255)})"


@dataclass(frozen=True)
class Palette:
    bg: str
    elevated: str
    sidebar: str
    surface: str
    card: str
    card_alt: str
    hover: str
    active: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_soft: str
    secondary: str
    text: str
    text_soft: str
    text_muted: str
    border: str
    border_soft: str
    danger: str
    warning: str
    success: str
    shadow: str


def build_palette(preset: str = "onyx", accent: str = ACCENT_DEFAULT) -> Palette:
    accent = accent if accent.startswith("#") and len(accent) == 7 else ACCENT_DEFAULT
    accent_hover = mix(accent, "#FFFFFF", 0.16)
    accent_pressed = mix(accent, "#000000", 0.16)
    accent_soft = with_alpha(accent, 0.12)
    if preset == "graphite":
        bg, elevated, sidebar, card, card_alt = "#050505", "#0B0B0B", "#0C0C0C", "#151515", "#101010"
    elif preset == "midnight":
        bg, elevated, sidebar, card, card_alt = "#010306", "#060B10", "#070C12", "#0D151C", "#0A1016"
    else:
        bg, elevated, sidebar, card, card_alt = "#000000", "#080808", "#0A0A0A", "#111111", "#0D0D0D"
    return Palette(
        bg=bg,
        elevated=elevated,
        sidebar=sidebar,
        surface=card_alt,
        card=card,
        card_alt=card_alt,
        hover="#1B1B1B" if preset != "midnight" else "#14202A",
        active="#202020" if preset != "midnight" else "#152733",
        accent=accent,
        accent_hover=accent_hover,
        accent_pressed=accent_pressed,
        accent_soft=accent_soft,
        secondary="#727272",
        text="#F5F5F5",
        text_soft="#C7C7C7",
        text_muted="#888888",
        border="#202020" if preset != "midnight" else "#16232D",
        border_soft="#141414" if preset != "midnight" else "#0D1921",
        danger="#FF5C6C",
        warning="#F0B429",
        success=accent,
        shadow="#000000",
    )


_UI_FAMILIES = [
    "Inter",
    "Segoe UI Variable Text",
    "Segoe UI Variable Display",
    "Segoe UI",
    "SF Pro Text",
    "Helvetica Neue",
    "Arial",
]
_DISPLAY_FAMILIES = ["Inter Display", "Segoe UI Variable Display", "Segoe UI Semibold", "Segoe UI", "Arial"]


def _first_available(candidates: list[str], fallback: str = "Segoe UI") -> str:
    available = set(QFontDatabase.families())
    for family in candidates:
        if family in available:
            return family
    return fallback


def ui_font_family(preferred: str = "Inter") -> str:
    families = [preferred] if preferred else []
    return _first_available(families + _UI_FAMILIES)


def display_font_family(preferred: str = "Inter") -> str:
    return _first_available([preferred] + _DISPLAY_FAMILIES)


def font(size: int = 13, weight: int = 400, family: str | None = None, letter_spacing: float = 0.0) -> QFont:
    f = QFont(family or _first_available(_UI_FAMILIES), size)
    f.setWeight(QFont.Weight(weight))
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    if letter_spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    return f


def stylesheet(palette: Palette, density: str = "comfortable", radius: int = 10) -> str:
    p = palette
    compact = density == "compact"
    nav_h = 34 if compact else 38
    row_h = 28 if compact else 32
    qss = f"""
* {{
    outline: none;
}}
QWidget {{
    background: transparent;
    color: {p.text};
    font-family: "{ui_font_family()}";
    font-size: 13px;
    selection-background-color: {p.accent};
    selection-color: #001A14;
}}
QMainWindow, QWidget#Root, QWidget#PageSurface, QStackedWidget {{
    background-color: {p.bg};
}}
QToolTip {{
    background-color: #101010;
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 6px 8px;
    font-size: 12px;
}}
QLabel {{
    background: transparent;
}}
QLabel#Muted {{ color: {p.text_muted}; }}
QLabel#Soft {{ color: {p.text_soft}; }}
QLabel#Accent {{ color: {p.accent}; }}
QLabel#PageTitle {{
    color: {p.text};
    font-size: 26px;
    font-weight: 650;
    letter-spacing: -0.4px;
}}
QLabel#PageSubtitle {{
    color: {p.text_muted};
    font-size: 13px;
}}
QLabel#SectionTitle {{
    color: {p.text};
    font-size: 16px;
    font-weight: 600;
    letter-spacing: -0.1px;
}}
QLabel#CardTitle {{
    color: {p.text};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#Badge {{
    color: {p.text_muted};
    background: #151515;
    border-radius: 5px;
    padding: 2px 7px;
    font-size: 10px;
    font-weight: 600;
}}
QLabel#AccentBadge {{
    color: {p.accent};
    background: {p.accent_soft};
    border-radius: 5px;
    padding: 2px 7px;
    font-size: 10px;
    font-weight: 600;
}}

QFrame#Hairline {{
    background-color: {p.border_soft};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}
QFrame#Card {{
    background-color: {p.card};
    border: 1px solid {p.border_soft};
    border-radius: {radius}px;
}}
QFrame#QuietCard {{
    background-color: {p.card_alt};
    border: 1px solid {p.border_soft};
    border-radius: {radius}px;
}}
QFrame#Drawer {{
    background-color: {p.elevated};
    border-left: 1px solid {p.border};
}}
QFrame#Dialog {{
    background-color: {p.elevated};
    border: 1px solid {p.border};
    border-radius: 14px;
}}
QFrame#Palette {{
    background-color: #0B0B0B;
    border: 1px solid #292929;
    border-radius: 14px;
}}
QFrame#Toast {{
    background-color: #151515;
    border: 1px solid #2A2A2A;
    border-radius: 10px;
}}

QPushButton {{
    background: transparent;
    border: none;
    border-radius: 7px;
    color: {p.text};
    padding: 7px 12px;
    font-weight: 500;
}}
QPushButton:hover {{ background-color: {p.hover}; }}
QPushButton:pressed {{ background-color: {p.active}; }}
QPushButton:disabled {{ color: #555555; }}
QPushButton#Primary {{
    background-color: {p.accent};
    color: #001912;
    font-weight: 650;
    padding: 9px 18px;
    border-radius: 8px;
}}
QPushButton#Primary:hover {{ background-color: {p.accent_hover}; }}
QPushButton#Primary:pressed {{ background-color: {p.accent_pressed}; }}
QPushButton#Primary:disabled {{ background-color: #22312D; color: #5B6E69; }}
QPushButton#Secondary {{
    background-color: #101010;
    border: 1px solid {p.border};
    color: {p.text};
    padding: 8px 14px;
    border-radius: 8px;
}}
QPushButton#Secondary:hover {{ background-color: #171717; border-color: #303030; }}
QPushButton#Ghost {{
    background-color: transparent;
    color: {p.text_muted};
    padding: 7px 10px;
}}
QPushButton#Ghost:hover {{ background-color: {p.hover}; color: {p.text}; }}
QPushButton#Danger {{ background: transparent; color: {p.danger}; border: 1px solid #3A1D22; }}
QPushButton#Danger:hover {{ background: #251014; }}
QPushButton#IconButton {{
    background: transparent;
    border: none;
    border-radius: 7px;
    padding: 0px;
}}
QPushButton#IconButton:hover {{ background-color: {p.hover}; }}
QPushButton#IconButton:checked {{ background-color: {p.accent_soft}; }}
QPushButton#PlayerIcon {{
    background: transparent;
    border: none;
    border-radius: 8px;
    padding: 0px;
}}
QPushButton#PlayerIcon:hover {{ background: rgba(255,255,255,0.10); }}
QPushButton#PlayerIcon:checked {{ background: {p.accent_soft}; }}
QPushButton#WindowControl {{
    background: transparent;
    border: none;
    border-radius: 0px;
}}
QPushButton#WindowControl:hover {{ background: #1A1A1A; }}
QPushButton#WindowClose:hover {{ background: #C42B1C; }}

QToolButton {{
    background: transparent;
    border: none;
    color: {p.text_muted};
    padding: 6px;
    border-radius: 6px;
}}
QToolButton:hover {{ background: {p.hover}; color: {p.text}; }}

QLineEdit {{
    background-color: #0D0D0D;
    border: 1px solid #1C1C1C;
    border-radius: 8px;
    padding: 8px 12px;
    color: {p.text};
    selection-background-color: {p.accent};
    selection-color: #001A14;
}}
QLineEdit:hover {{ border-color: #262626; }}
QLineEdit:focus {{ border-color: #333333; background-color: #101010; }}
QLineEdit#SearchInput {{
    background-color: #0C0C0C;
    border: 1px solid #1B1B1B;
    border-radius: 8px;
    padding-left: 34px;
    padding-right: 72px;
    min-height: 20px;
}}
QLineEdit#SearchInput:focus {{ background-color: #101010; border-color: #2D2D2D; }}
QLineEdit:disabled {{ color: #555555; }}

QTextEdit, QPlainTextEdit, QTextBrowser {{
    background-color: transparent;
    border: none;
    color: {p.text};
    selection-background-color: {p.accent};
    selection-color: #001A14;
}}
QTextBrowser#Reader {{
    background-color: {p.elevated};
    border: 1px solid {p.border_soft};
    border-radius: {radius}px;
    padding: 28px 34px;
}}

QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QAbstractScrollArea {{ background: transparent; }}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px 1px 2px 1px;
}}
QScrollBar::handle:vertical {{
    background: #232323;
    min-height: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical:hover {{ background: #383838; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 1px 2px;
}}
QScrollBar::handle:horizontal {{
    background: #232323;
    min-width: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:horizontal:hover {{ background: #383838; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}

QMenu {{
    background-color: #0E0E0E;
    border: 1px solid #272727;
    border-radius: 9px;
    padding: 5px;
    color: {p.text};
}}
QMenu::item {{
    padding: 7px 30px 7px 30px;
    border-radius: 5px;
    margin: 1px 2px;
    font-size: 12px;
}}
QMenu::item:selected {{ background-color: #1C1C1C; }}
QMenu::item:disabled {{ color: #555555; }}
QMenu::separator {{ height: 1px; background: #222222; margin: 5px 8px; }}
QMenu::icon {{ left: 9px; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 8px; }}

QComboBox {{
    background-color: #0F0F0F;
    border: 1px solid #242424;
    border-radius: 7px;
    padding: 6px 28px 6px 10px;
    min-height: 18px;
    color: {p.text};
}}
QComboBox:hover {{ border-color: #333333; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: none; width: 0px; }}
QComboBox QAbstractItemView {{
    background: #0E0E0E;
    border: 1px solid #272727;
    border-radius: 7px;
    padding: 4px;
    color: {p.text};
    selection-background-color: #1D1D1D;
    selection-color: {p.text};
    outline: none;
}}

QSlider::groove:horizontal {{
    height: 3px;
    background: #262626;
    border-radius: 1px;
}}
QSlider::sub-page:horizontal {{
    background: {p.accent};
    border-radius: 1px;
}}
QSlider::add-page:horizontal {{
    background: #262626;
    border-radius: 1px;
}}
QSlider::handle:horizontal {{
    background: #FFFFFF;
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 6px;
}}
QSlider::handle:horizontal:hover {{ background: {p.accent}; }}
QSlider::groove:vertical {{
    width: 3px;
    background: #262626;
    border-radius: 1px;
}}
QSlider::sub-page:vertical {{ background: #262626; }}
QSlider::add-page:vertical {{ background: {p.accent}; }}
QSlider::handle:vertical {{
    background: #FFFFFF; width: 12px; height: 12px; margin: 0 -5px; border-radius: 6px;
}}

QCheckBox, QRadioButton {{ spacing: 8px; color: {p.text_soft}; }}
QCheckBox::indicator {{
    width: 16px; height: 16px;
    border-radius: 4px;
    border: 1px solid #333333;
    background: #0C0C0C;
}}
QCheckBox::indicator:hover {{ border-color: #4A4A4A; }}
QCheckBox::indicator:checked {{
    background: {p.accent};
    border-color: {p.accent};
}}
QCheckBox::indicator:disabled {{ background: #111111; border-color: #222222; }}

QListWidget, QListView, QTreeView, QTableView {{
    background: transparent;
    border: none;
    outline: none;
    color: {p.text};
    selection-background-color: transparent;
}}
QListView::item {{ border: none; min-height: {row_h}px; }}
QHeaderView::section {{
    background: #0D0D0D;
    color: {p.text_muted};
    border: none;
    border-bottom: 1px solid {p.border};
    padding: 7px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QTableWidget, QTableView {{
    background: #0B0B0B;
    border: 1px solid {p.border_soft};
    border-radius: 8px;
    gridline-color: #181818;
    selection-background-color: #17241F;
    selection-color: {p.text};
}}
QTableWidget::item, QTableView::item {{ padding: 4px 6px; }}

QTabWidget::pane {{ border: none; background: transparent; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{
    background: transparent;
    color: {p.text_muted};
    padding: 7px 14px;
    border-radius: 6px;
    margin-right: 4px;
}}
QTabBar::tab:selected {{ background: #171717; color: {p.text}; }}
QTabBar::tab:hover {{ color: {p.text}; }}

QSplitter::handle {{ background: transparent; }}
QProgressBar {{
    background: #161616;
    border: none;
    border-radius: 2px;
    height: 4px;
    text-align: center;
}}
QProgressBar::chunk {{ background: {p.accent}; border-radius: 2px; }}

QDialog {{ background-color: {p.elevated}; }}
QMessageBox {{ background-color: {p.elevated}; }}
QMessageBox QLabel {{ color: {p.text}; }}
QMessageBox QPushButton {{
    background: #171717; border: 1px solid {p.border}; border-radius: 7px;
    padding: 7px 16px; min-width: 72px;
}}
QMessageBox QPushButton:hover {{ background: #202020; }}

QKeySequenceEdit {{
    background: #0F0F0F;
    border: 1px solid #252525;
    border-radius: 6px;
    padding: 5px 8px;
    color: {p.text};
}}
QKeySequenceEdit:focus {{ border-color: {p.accent}; }}

QStatusBar {{
    background: {p.bg};
    border-top: 1px solid {p.border_soft};
    color: {p.text_muted};
    font-size: 11px;
}}
QStatusBar::item {{ border: none; }}

QGraphicsView {{ background: {p.bg}; border: none; }}

QSplashScreen {{ background: {p.bg}; }}

#NavItem {{
    background: transparent;
    border-radius: 7px;
    min-height: {nav_h}px;
    max-height: {nav_h}px;
}}
#NavItem:hover {{ background: {p.hover}; }}
"""
    return qss


def apply_theme(app: QApplication, preset: str, accent: str, density: str, radius: int, font_family: str) -> Palette:
    palette = build_palette(preset, accent)
    ui_family = ui_font_family(font_family)
    app.setFont(font(13, 400, ui_family))
    app.setStyleSheet(stylesheet(palette, density, radius))

    qt_palette = QPalette()
    qt_palette.setColor(QPalette.ColorRole.Window, QColor(palette.bg))
    qt_palette.setColor(QPalette.ColorRole.WindowText, QColor(palette.text))
    qt_palette.setColor(QPalette.ColorRole.Base, QColor(palette.elevated))
    qt_palette.setColor(QPalette.ColorRole.AlternateBase, QColor(palette.card))
    qt_palette.setColor(QPalette.ColorRole.Text, QColor(palette.text))
    qt_palette.setColor(QPalette.ColorRole.Button, QColor(palette.card))
    qt_palette.setColor(QPalette.ColorRole.ButtonText, QColor(palette.text))
    qt_palette.setColor(QPalette.ColorRole.Highlight, QColor(palette.accent))
    qt_palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#001A14"))
    qt_palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#101010"))
    qt_palette.setColor(QPalette.ColorRole.ToolTipText, QColor(palette.text))
    qt_palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(palette.text_muted))
    qt_palette.setColor(QPalette.ColorRole.Mid, QColor(palette.border))
    qt_palette.setColor(QPalette.ColorRole.Dark, QColor(palette.card))
    qt_palette.setColor(QPalette.ColorRole.Light, QColor(palette.text_soft))
    qt_palette.setColor(QPalette.ColorRole.Text, QColor(palette.text))
    qt_palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#555555"))
    qt_palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#555555"))
    app.setPalette(qt_palette)
    return palette

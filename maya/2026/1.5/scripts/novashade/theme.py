"""Maya-default neutral light-gray studio theme ("xám trắng") with dark canvas for NovaShade."""

from __future__ import annotations

CANVAS_BG = "#2b2b2b"
CANVAS_GRID_DOT = "#353535"
CANVAS_GRID_MAJOR = "#282828"

PANEL_BG = "#4E4E4E"
CARD_BG = "#4A4A4A"
CARD_BG_ALT = "#525252"
CARD_HEADER_BG = "#5B5B5B"
CARD_BORDER = "#707070"
CARD_BORDER_SELECTED = "#18a3ff"
CARD_HEADER_TEXT = "#FFFFFF"
TEXT_PRIMARY = "#F7F7F7"
TEXT_SECONDARY = "#E0E0E0"
TEXT_MUTED = "#B8B8B8"

ACCENT_BLUE = "#66C2FF"
ACCENT_RED = "#E86872"
ACCENT_GREEN = "#54DC92"
ACCENT_AMBER = "#F2BA44"

WIRE_COLOR_DEFAULT = "#C4C9D2"
WIRE_COLOR_ACTIVE = "#FFFFFF"
WIRE_COLOR_SELECTED = "#6CC4FF"

CATEGORY_COLORS = {
    "RS Shader": "#E05A66",
    "RS Texture": "#32B892",
    "RS Utility": "#E8A63C",
    "Arnold Shader": "#4DA3F7",
    "Arnold Texture": "#34BD8A",
    "Arnold Utility": "#E5A93C",
    "VRay Shader": "#EB8A3C",
    "VRay Texture": "#34BD8A",
    "VRay Utility": "#E5A93C",
    "Shader": "#6F93EB",
    "Texture": "#38BD82",
    "Utility": "#E5AD42",
    "Shading Group": "#A57EF5",
    "RS Light": "#F2C94C",
    "Arnold Light": "#F2C94C",
    "VRay Light": "#F2C94C",
    "Light": "#F2C94C",
}

PORT_TYPE_COLORS = {
    "color": "#F5C542",
    "float": "#5CC3F0",
    "vector": "#B388FF",
    "shader": "#4BD68A",
    "int": "#EC79B6",
    "bool": "#EC79B6",
    "enum": "#EC79B6",
    "string": "#D0D4DC",
    "other": "#D0D4DC",
}

BACKDROP_PRESETS = [
    ("Ocean Blue", "#3B6EA5"),
    ("Teal", "#2E7D6F"),
    ("Amber", "#A67C37"),
    ("Crimson", "#9E4752"),
    ("Purple", "#6E5296"),
    ("Forest Green", "#4A7C4E"),
    ("Magenta", "#94487B"),
    ("Graphite", "#5A5F66"),
]


def get_category_color(category: str) -> str:
    return CATEGORY_COLORS.get(category, "#6F93EB")


def get_port_color(data_type: str) -> str:
    return PORT_TYPE_COLORS.get(data_type, PORT_TYPE_COLORS["other"])


APP_QSS = f"""
QMainWindow, QWidget {{
    background-color: {PANEL_BG};
    color: {TEXT_PRIMARY};
    font-family: "Segoe UI", "Inter", "Arial", sans-serif;
    font-size: 13px;
}}

QToolBar {{
    background-color: #3E3E3E;
    border-bottom: 1px solid #2D2D2D;
    spacing: 3px;
    padding: 4px 8px;
}}

QToolBar::separator {{
    background-color: #565656;
    width: 1px;
    margin: 4px 6px;
}}

QToolButton, QPushButton {{
    background-color: #5E5E5E;
    color: {TEXT_PRIMARY};
    border: 1px solid #767676;
    border-radius: 5px;
    padding: 4px 9px;
    font-weight: 500;
}}

QToolButton:hover, QPushButton:hover {{
    background-color: #6B6B6B;
    border-color: #888888;
}}

QToolButton:pressed, QPushButton:pressed {{
    background-color: #4B4B4B;
}}

QToolButton:checked {{
    background-color: #4B89B8;
    border-color: #63A3D4;
    color: #FFFFFF;
}}

QToolBar QToolButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 4px 5px;
    min-width: 24px;
    min-height: 22px;
}}

QToolBar QToolButton:hover {{
    background-color: #545454;
    border-color: #6C6C6C;
}}

QToolBar QToolButton:pressed {{
    background-color: #424242;
}}

QToolBar QToolButton:checked {{
    background-color: #3D78A8;
    border-color: #5B9CD1;
    color: #FFFFFF;
}}

QToolBar QToolButton#SoloBtn:checked {{
    background-color: #B87B24;
    border-color: #E09F3E;
    color: #FFFFFF;
}}

QPushButton#PrimaryBtn, QToolButton#PrimaryBtn, QToolBar QToolButton#PrimaryBtn {{
    background-color: #4B89B8;
    border: 1px solid #63A3D4;
    color: #FFFFFF;
    font-weight: 600;
    padding: 4px 10px 4px 8px;
}}

QPushButton#PrimaryBtn:hover, QToolButton#PrimaryBtn:hover, QToolBar QToolButton#PrimaryBtn:hover {{
    background-color: #5897C8;
    border-color: #77B3E2;
}}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background-color: #383838;
    color: {TEXT_PRIMARY};
    border: 1px solid #666666;
    border-radius: 4px;
    padding: 3px 7px;
    selection-background-color: #4B89B8;
}}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border-color: {ACCENT_BLUE};
}}

QComboBox::drop-down {{
    border: none;
    width: 18px;
}}

QComboBox QAbstractItemView {{
    background-color: #444444;
    color: {TEXT_PRIMARY};
    border: 1px solid #686868;
    selection-background-color: #4B89B8;
}}

QListWidget, QTreeWidget {{
    background-color: #383838;
    border: 1px solid #606060;
    border-radius: 5px;
    outline: none;
}}

QListWidget::item {{
    padding: 3px 6px;
    border-radius: 4px;
}}

QListWidget::item:selected {{
    background-color: #4B89B8;
    color: #FFFFFF;
}}

QScrollArea {{
    border: none;
    background-color: transparent;
}}

QScrollBar:vertical {{
    background: #3E3E3E;
    width: 7px;
    margin: 0px;
}}

QScrollBar::handle:vertical {{
    background: #686868;
    min-height: 24px;
    border-radius: 3px;
}}

QScrollBar::handle:vertical:hover {{
    background: #7C7C7C;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QScrollBar:horizontal {{
    background: #3E3E3E;
    height: 7px;
}}

QScrollBar::handle:horizontal {{
    background: #686868;
    min-width: 24px;
    border-radius: 3px;
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}

QSplitter::handle {{
    background-color: #3B3B3B;
    width: 2px;
}}

QSplitter::handle:hover {{
    background-color: {ACCENT_BLUE};
}}

QStatusBar {{
    background-color: #424242;
    color: {TEXT_SECONDARY};
    border-top: 1px solid #363636;
    font-size: 12px;
}}

QMenuBar {{
    background-color: #444444;
    color: #EBEBEB;
    border-bottom: 1px solid #353535;
    padding: 1px 4px;
    spacing: 2px;
    font-size: 13px;
}}

QMenuBar::item {{
    background: transparent;
    padding: 4px 8px;
    border-radius: 3px;
}}

QMenuBar::item:selected {{
    background-color: #585858;
    color: #FFFFFF;
}}

QMenuBar::item:pressed {{
    background-color: #4B89B8;
    color: #FFFFFF;
}}

QMenu {{
    background-color: #4A4A4A;
    color: {TEXT_PRIMARY};
    border: 1px solid #6E6E6E;
    border-radius: 6px;
    padding: 4px;
}}

QMenu::item {{
    padding: 5px 16px 5px 10px;
    border-radius: 4px;
}}

QMenu::item:selected {{
    background-color: #4B89B8;
    color: #FFFFFF;
}}

QMenu::separator {{
    height: 1px;
    background: #606060;
    margin: 4px 6px;
}}

QLabel#SectionHeader {{
    color: {TEXT_SECONDARY};
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.7px;
    padding: 3px 2px;
}}

QTabWidget::pane {{
    border: none;
    background-color: #1E1E1E;
}}

QTabBar {{
    background-color: #424242;
}}

QTabBar::tab {{
    background-color: #4D4D4D;
    color: #D8D8D8;
    border: 1px solid #5E5E5E;
    border-bottom: none;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
    padding: 5px 10px;
    margin-right: 2px;
    font-size: 12px;
    font-weight: 500;
    min-width: 75px;
    max-width: 190px;
}}

QTabBar::tab:hover {{
    background-color: #5A5A5A;
}}

QTabBar::tab:selected {{
    background-color: #1E1E1E;
    color: #FFFFFF;
    font-weight: 600;
    border-top: 2px solid #66C2FF;
}}

QTabBar::close-button {{
    subcontrol-position: right;
}}
"""

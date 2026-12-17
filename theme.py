"""Оформление в фирменном стиле 3dbio (3D Bioprinting Solutions).

Источник: логотип 3dbio и презентация «3DBio Food Proteintech».
Логотип — радужный градиент слева направо; цвета сняты с него:
  салатовый   #B7CE02      зелёный     #2CA949      бирюзовый #1CA0A4
  голубой     #2299D6      сиреневый   #9E5FA2      малиновый #E3007D
  красный     #E72B3D      оранжевый   #F07C06      жёлтый    #F9D510
Текст в презентации — тёмно-серый на белом, заголовки — синий #0070C0.
Шрифты презентации: Open Sans / Calibri; интерфейс берёт первый установленный.

Цветной интерфейс: у каждого раздела свой цвет из радуги логотипа (NAV_COLORS), у каждой
головки — свой (HEAD_COLORS). Статусные цвета (зелёный, оранжевый, красный) — функциональные,
для безопасности: «Стоп» и аварийный стоп всегда красные/оранжевые.
"""
import os

from PyQt5 import QtGui, QtWidgets, sip

BODY_FONTS = ["Open Sans", "Segoe UI", "Calibri", "Tahoma", "DejaVu Sans", "Arial"]
HEAD_FONTS = ["Open Sans", "Segoe UI Semibold", "Segoe UI", "Calibri", "Tahoma", "DejaVu Sans", "Arial"]

_ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
_CHECK = os.path.join(_ASSETS, "check.svg").replace("\\", "/")
LOGO = os.path.join(_ASSETS, "logo.png")
LOGO_FULL = os.path.join(_ASSETS, "logo_full.png")
# Логотип МИСИС под логотипом 3dbio. Файл кладётся в assets: logo_misis.png (или .svg);
# для тёмной темы можно положить светлый вариант logo_misis_dark.png (.svg) — иначе берётся обычный.


def partner_logo() -> str | None:
    """Путь к логотипу МИСИС для текущей темы; None — файла нет."""
    names = (["logo_misis_dark"] if THEME == "dark" else []) + ["logo_misis"]
    for n in names:
        for ext in (".png", ".svg"):
            p = os.path.join(_ASSETS, n + ext)
            if os.path.exists(p):
                return p
    return None

BRAND = {
    "lime": "#B7CE02",
    "green": "#2CA949",
    "teal": "#1CA0A4",
    "blue": "#2299D6",
    "violet": "#9E5FA2",
    "magenta": "#E3007D",
    "red": "#E72B3D",
    "orange": "#F07C06",
    "yellow": "#F9D510",
    "ink": "#3F403F",        # текст презентации
    "title": "#0070C0",      # заголовки презентации
}

# Радуга логотипа — для полос, прогресса, активных элементов
GRADIENT = ("qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #B7CE02, stop:0.18 #2CA949, "
            "stop:0.36 #1CA0A4, stop:0.5 #2299D6, stop:0.64 #9E5FA2, stop:0.78 #E3007D, "
            "stop:0.9 #F07C06, stop:1 #F9D510)")
# Холодная часть радуги — под белый текст (на жёлтом белый не читается)
GRADIENT_COOL = ("qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2CA949, stop:0.5 #2299D6, "
                 "stop:1 #9E5FA2)")

LIGHT = {
    "bg": "#F5F6F8",
    "surface": "#FFFFFF",
    "surface2": "#F3F4F7",
    "border": "#E0E3EA",
    "text": "#4A4C52",
    "strong": "#26272B",
    "muted": "#8A8E99",
    "accent": "#1A8BCB",         # голубой логотипа, чуть темнее — белый текст читается
    "accent_hover": "#1474AB",
    "accent_soft": "#E2F1FA",
    "nav": "#FFFFFF",
    "nav_text": "#55585F",
    "nav_hover": "#F1F2F5",
    "ok": "#1E9A45",
    "ok_soft": "#E1F4E7",
    "warn": "#D97706",
    "warn_soft": "#FDF0DC",
    "danger": "#E0313F",
    "danger_hover": "#B9222F",
    "danger_soft": "#FCE4E6",
    "disabled": "#C3C7D0",
    "idle_soft": "#ECEEF2",
    "grid": "#EEF0F4",
    "grid3d": "#E4E7EE",
    "guide": "#C9CDD6",
    "travel": "#B9BEC9",
    "marker_bg": "#FFFFFF",
    "cam_bg": "#101318",
}

DARK = {
    "bg": "#15171C",
    "surface": "#1E2128",
    "surface2": "#262A33",
    "border": "#333845",
    "text": "#C9CCD4",
    "strong": "#F4F5F7",
    "muted": "#8C92A0",
    "accent": "#2EA3E3",
    "accent_hover": "#1C8BC8",
    "accent_soft": "#183447",
    "nav": "#101216",
    "nav_text": "#B4B8C2",
    "nav_hover": "#1C1F26",
    "ok": "#34C06A",
    "ok_soft": "#16331F",
    "warn": "#F5A524",
    "warn_soft": "#3A2C12",
    "danger": "#FF4B57",
    "danger_hover": "#D9343F",
    "danger_soft": "#43191E",
    "disabled": "#4A505E",
    "idle_soft": "#2A2E38",
    "grid": "#23262E",
    "grid3d": "#2A2E37",
    "guide": "#454B59",
    "travel": "#5B6170",
    "marker_bg": "#1E2128",
    "cam_bg": "#08090B",
}

THEMES = {"light": LIGHT, "dark": DARK}
THEME = "light"
C = dict(LIGHT)      # текущие цвета; меняются на месте, поэтому все модули видят новые

# Цвета разделов (левое меню, полоса под заголовком страницы)
NAV_COLORS = {
    "home": BRAND["green"],
    "print": BRAND["teal"],
    "gen": BRAND["blue"],
    "manual": BRAND["violet"],
    "table": BRAND["magenta"],
    "calib": BRAND["orange"],
    "console": "#6B7280",
}

# Цвета головок 1–6 — по радуге логотипа, одинаковые во всём интерфейсе (карточки, превью)
HEAD_COLORS = [BRAND["green"], BRAND["teal"], BRAND["blue"], BRAND["violet"], BRAND["magenta"], BRAND["orange"]]

BODY_FONT = "Segoe UI"
HEAD_FONT = "Segoe UI"


def head_color(index: int) -> str:
    """Цвет головки по индексу 0..5."""
    return HEAD_COLORS[index % len(HEAD_COLORS)]


def pick_fonts() -> tuple[str, str]:
    """Выбрать установленные шрифты (нужен созданный QApplication)."""
    global BODY_FONT, HEAD_FONT
    fams = set(QtGui.QFontDatabase().families())
    BODY_FONT = next((f for f in BODY_FONTS if f in fams), "Arial")
    HEAD_FONT = next((f for f in HEAD_FONTS if f in fams), BODY_FONT)
    return BODY_FONT, HEAD_FONT


_styled: list = []       # (виджет, функция → стиль) — пересобираются при смене темы


def styled(w: QtWidgets.QWidget, make) -> QtWidgets.QWidget:
    """Задать виджету стиль, зависящий от цветов темы (обновится при переключении)."""
    w.setStyleSheet(make())
    _styled.append((w, make))
    return w


def set_theme(name: str) -> None:
    """Сменить палитру (до создания окна или вместе с apply_theme)."""
    global THEME
    THEME = name if name in THEMES else "light"
    C.clear()
    C.update(THEMES[THEME])


def apply_theme(name: str) -> None:
    """Переключить тему на лету: общий стиль, стили отдельных виджетов, перерисовка."""
    set_theme(name)
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    app.setStyleSheet(build_qss())
    alive = []
    for w, make in _styled:
        if not sip.isdeleted(w):
            w.setStyleSheet(make())
            alive.append((w, make))
    _styled[:] = alive
    for w in app.allWidgets():
        f = getattr(w, "theme_changed", None)
        if callable(f):
            f()
        w.update()


def nav_qss() -> str:
    """Кнопки разделов: у выбранной — фон цвета раздела, у остальных — цветная метка слева."""
    out = []
    for key, col in NAV_COLORS.items():
        out.append(
            f'QPushButton#NavButton[nav="{key}"] {{ border-left: 6px solid {col}; }}\n'
            f'QPushButton#NavButton[nav="{key}"]:checked {{ background: {col}; color: #FFFFFF; '
            f'border-left: 6px solid {col}; }}')
    return "\n".join(out)


def build_qss() -> str:
    b, h = BODY_FONT, HEAD_FONT
    return f"""
QWidget {{ background: {C['bg']}; color: {C['text']}; font-family: "{b}"; font-size: 19px; }}
QLabel {{ background: transparent; }}

/* ── навигация ── */
#Sidebar {{ background: {C['nav']}; border-right: 1px solid {C['border']}; }}
#NavScroll, #NavList, #NavScroll > QWidget > QWidget {{ background: transparent; }}
#Logo {{ background: transparent; }}
#BrandSub {{ font-size: 14px; color: {C['muted']}; }}
#BrandBar {{ background: {GRADIENT}; border-radius: 3px; }}
#Clock {{ font-family: "{h}"; font-size: 26px; font-weight: 700; color: {C['strong']}; }}
QPushButton#NavButton {{
    background: transparent; color: {C['nav_text']}; border: none; border-radius: 12px;
    text-align: left; padding: 0 18px; font-size: 20px; min-height: 64px;
}}
QPushButton#NavButton:pressed {{ background: {C['nav_hover']}; }}
QPushButton#NavButton:checked {{ font-weight: 700; }}
{nav_qss()}

/* ── верхняя панель ── */
#TopBar {{ background: {C['surface']}; }}
#TopBarLine {{ background: {GRADIENT}; }}
#PageTitle {{ font-family: "{h}"; font-size: 30px; font-weight: 700; color: {C['strong']}; }}
#ReadoutName {{ font-size: 14px; color: {C['muted']}; }}
#ReadoutValue {{ font-size: 24px; font-weight: 700; color: {C['strong']}; }}

/* ── карточки ── */
QFrame#Card {{ background: {C['surface']}; border: 1px solid {C['border']}; border-radius: 16px; }}
QFrame#Card QLabel {{ background: transparent; }}
#CardTitle {{ font-family: "{h}"; font-size: 21px; font-weight: 700; color: {C['strong']}; }}
#CardHint {{ font-size: 15px; color: {C['muted']}; }}
#Muted {{ color: {C['muted']}; font-size: 16px; }}
#BigValue {{ font-size: 44px; font-weight: 700; color: {C['strong']}; }}
#CoordValue {{ font-size: 36px; font-weight: 700; color: {C['strong']}; }}
#MidValue {{ font-size: 28px; font-weight: 700; color: {C['strong']}; }}
#TileName {{ font-size: 15px; color: {C['muted']}; }}
#TileValue {{ font-size: 28px; font-weight: 700; color: {C['strong']}; }}

/* ── кнопки ── */
QPushButton {{
    background: {C['surface2']}; color: {C['strong']}; border: 1px solid {C['border']};
    border-radius: 12px; min-height: 64px; padding: 0 20px; font-size: 19px; font-weight: 700;
}}
QPushButton:pressed {{ background: {C['accent_soft']}; border-color: {C['accent']}; }}
QPushButton:disabled {{ color: {C['disabled']}; background: {C['surface2']}; border-color: {C['border']}; }}
QPushButton[kind="primary"] {{ background: {C['accent']}; color: #FFFFFF; border: none; }}
QPushButton[kind="primary"]:pressed {{ background: {C['accent_hover']}; }}
QPushButton[kind="primary"]:disabled {{ background: {C['disabled']}; color: #FFFFFF; }}
QPushButton[kind="go"] {{ background: {GRADIENT_COOL}; color: #FFFFFF; border: none; font-size: 21px; }}
QPushButton[kind="go"]:pressed {{ background: {C['accent_hover']}; }}
QPushButton[kind="go"]:disabled {{ background: {C['disabled']}; color: #FFFFFF; }}
QPushButton[kind="danger"] {{ background: {C['danger']}; color: #FFFFFF; border: none; }}
QPushButton[kind="danger"]:pressed {{ background: {C['danger_hover']}; }}
QPushButton[kind="danger"]:disabled {{ background: {C['disabled']}; color: #FFFFFF; }}
QPushButton[kind="estop"] {{
    background: {C['danger']}; color: #FFFFFF; border: 3px solid #9E1A15; border-radius: 14px;
    font-size: 20px; font-weight: 800; min-height: 80px; padding: 0 18px;
}}
QPushButton[kind="estop"]:pressed {{ background: #9E1A15; }}
QPushButton[kind="stop"] {{
    background: {C['warn_soft']}; color: {C['warn']}; border: 3px solid {C['warn']}; border-radius: 14px;
    font-size: 20px; font-weight: 800; min-height: 80px; padding: 0 18px;
}}
QPushButton[kind="stop"]:pressed {{ background: {C['warn']}; color: #FFFFFF; }}
QPushButton#SideButton {{
    background: {C['surface2']}; color: {C['nav_text']}; border: 1px solid {C['border']}; border-radius: 12px;
    min-height: 56px; padding: 0 4px; font-size: 17px; font-weight: 700;
}}
QPushButton#SideButton:pressed {{ background: {C['accent_soft']}; }}
QLabel#Toast {{ background: {C['warn_soft']}; color: {C['warn']}; border: 2px solid {C['warn']};
    border-radius: 14px; font-size: 20px; font-weight: 700; padding: 8px 24px; }}
QDialog#PowerDialog {{ background: {C['bg']}; border: 2px solid {C['border']}; border-radius: 18px; }}
#DialogTitle {{ font-family: "{h}"; font-size: 28px; font-weight: 700; color: {C['strong']}; }}
QPushButton[kind="jog"] {{ font-size: 28px; min-width: 96px; min-height: 96px; border-radius: 16px; }}
QPushButton[kind="jog"][active="true"] {{ background: {C['accent']}; color: #FFFFFF; border-color: {C['accent']}; }}
QPushButton[kind="hold"][active="true"] {{ background: {C['accent']}; color: #FFFFFF; border-color: {C['accent']}; }}
QPushButton[kind="toggle"]:checked {{ background: {C['accent']}; color: #FFFFFF; border-color: {C['accent']}; }}
QPushButton[kind="seg"] {{ min-height: 56px; border-radius: 10px; padding: 0 14px; }}
QPushButton[kind="seg"]:checked {{ background: {C['accent']}; color: #FFFFFF; border-color: {C['accent']}; }}
QPushButton[kind="step"] {{ min-width: 64px; max-width: 64px; font-size: 28px; padding: 0; }}
QPushButton[kind="small"] {{ min-height: 52px; min-width: 52px; padding: 0 12px; font-size: 17px; border-radius: 10px; }}
QPushButton[kind="small"]:checked {{ background: {C['accent']}; color: #FFFFFF; border-color: {C['accent']}; }}

/* ── поля ── */
QLineEdit, QComboBox, QSpinBox {{
    background: {C['surface']}; border: 1px solid {C['border']}; border-radius: 10px;
    min-height: 56px; padding: 0 14px; font-size: 19px; color: {C['strong']};
}}
QLineEdit:focus, QComboBox:focus {{ border: 2px solid {C['accent']}; }}
QComboBox::drop-down {{ width: 44px; border: none; }}
QComboBox QAbstractItemView {{ font-size: 19px; background: {C['surface']}; selection-background-color: {C['accent_soft']}; selection-color: {C['strong']}; }}
QPlainTextEdit {{
    background: {C['surface']}; border: 1px solid {C['border']}; border-radius: 10px; color: {C['strong']};
    font-family: "Consolas", "DejaVu Sans Mono", monospace; font-size: 16px; padding: 6px;
}}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: {C['surface2']}; border: 1px solid {C['border']}; padding: 12px 24px; font-size: 17px; font-weight: 700; color: {C['text']}; border-radius: 10px; margin-right: 8px; }}
QTabBar::tab:selected {{ background: {C['accent']}; color: #FFFFFF; border-color: {C['accent']}; }}
QProgressBar {{
    background: {C['surface2']}; border: 1px solid {C['border']}; border-radius: 10px; color: {C['strong']};
    min-height: 26px; max-height: 26px; text-align: center; font-size: 15px; font-weight: 700;
}}
QProgressBar::chunk {{ background: {GRADIENT}; border-radius: 9px; }}
QSlider {{ background: transparent; }}
QSlider::groove:horizontal {{ height: 10px; background: {C['border']}; border-radius: 5px; }}
QSlider::sub-page:horizontal {{ background: {C['accent']}; border-radius: 5px; }}
QSlider::handle:horizontal {{ width: 40px; height: 40px; margin: -16px 0; border-radius: 20px; background: {C['surface']}; border: 3px solid {C['accent']}; }}
QSlider::groove:vertical {{ width: 10px; background: {C['border']}; border-radius: 5px; }}
QSlider::add-page:vertical {{ background: {C['accent']}; border-radius: 5px; }}
QSlider::handle:vertical {{ width: 40px; height: 40px; margin: 0 -16px; border-radius: 20px; background: {C['surface']}; border: 3px solid {C['accent']}; }}
QCheckBox {{ spacing: 14px; font-size: 18px; background: transparent; color: {C['strong']}; }}
QCheckBox::indicator {{ width: 34px; height: 34px; border-radius: 8px; border: 2px solid {C['border']}; background: {C['surface']}; }}
QCheckBox::indicator:checked {{ background: {C['accent']}; border-color: {C['accent']}; image: url({_CHECK}); }}
QScrollBar:vertical {{ width: 16px; background: transparent; }}
QScrollBar::handle:vertical {{ background: {C['border']}; border-radius: 8px; min-height: 60px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QTableWidget {{ background: {C['surface']}; border: none; gridline-color: {C['border']}; font-size: 16px; color: {C['strong']}; }}
QHeaderView::section {{ background: {C['surface2']}; border: none; border-bottom: 1px solid {C['border']}; padding: 8px; font-size: 15px; color: {C['muted']}; }}
QToolTip {{ background: {C['strong']}; color: {C['surface']}; border: none; padding: 8px; font-size: 16px; }}
QMessageBox QLabel {{ font-size: 19px; color: {C['strong']}; }}
QMessageBox QPushButton {{ min-width: 140px; }}
"""

"""Настройки пульта мембранного биопринтера 3dbio.

Железо (по схеме, см. README, раздел «Железо»):
- плата 1 (Octopus «R», num1): X, Y, головки 4–6 (Z, E, сервопривод и концевик захвата), лазерная система;
- плата 2 (Octopus «L», num2): стол (два мотора, порты X и Y платы), головки 1–3;
- обе платы — через W5500 и сетевой коммутатор к ПК Beelink; шлюз tcp_to_udp на ПК.
Кинематика декартова: все головки висят на одной каретке XY, у каждой своя Z и свой поршень E.
Во время печати выбранные головки печатают одновременно: шлюз шлёт им одинаковые Z и E,
каждой — со своей поправкой по Z из калибровки лазером.

Постоянные параметры железа лежат здесь. Пользовательские (адрес, демо, материалы головок,
выбранные головки, …) сохраняются в settings.json рядом с программой.

Номера моторов — как в прошивке и шлюзе (Z_MOTORS_MASK / E_MOTORS_MASK, head_z_motor /
head_e_motor): на каждой плате 0, 1 — X/Y или стол, затем Z, E, Z, E, Z, E (моторы 2–7):
Z = 2, 4, 6, E = 3, 5, 7. Сервоприводы и концевики захвата — 0, 1, 2 по порядку головок платы.
⚠ Шаг головок на каретке (pitch) — предположение; сверить.
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field, asdict

APP_NAME = "3dbio Print"
APP_VERSION = "0.1"
APP_SUBTITLE = "Мембранный биопринтер"
APP_TITLE = f"{APP_NAME} {APP_VERSION} — пульт мембранного биопринтера"
APP_DIR = os.path.dirname(os.path.abspath(__file__))          # модули и assets
DATA_DIR = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else APP_DIR
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
ICON_FILE = os.path.join(APP_DIR, "assets", "icon.png")


# ── Связь ──────────────────────────────────────────────────────────────
DEFAULT_HOST = "127.0.0.1"      # шлюз tcp_to_udp.exe на этом же ПК
DEFAULT_PORT = 62000
RECONNECT_MS = 1000

# ── Шлюз tcp_to_udp ────────────────────────────────────────────────────
_ROOT = os.path.dirname(DATA_DIR) if getattr(sys, "frozen", False) else os.path.dirname(APP_DIR)
DEFAULT_GATEWAY_PATH = os.path.join(_ROOT, "serv", "tcp_to_udp.exe")
GATEWAY_WAIT_S = 40             # сколько ждать при запуске, пока шлюз и обе платы выйдут на связь
BOARDS = (1, 2)                 # платы, без которых «не на связи»

# ── Оценка времени программы ───────────────────────────────────────────
TOOL_CHANGE_EST_S = 5.0         # T / M650: смена набора головок — подъём и опускание Z
HOME_EST_S = 30.0               # базирование G28
CALIB_EST_S = 20.0              # калибровка одной головки лазером
E_SPIKE_WARN = 0.05             # с какого E в начале участка предупреждать о выбросе, мм

# ── Термостол (только нагрев) ──────────────────────────────────────────
# Нагревом стола управляет плата BED_BOARD (Marlin: M140 S<°C>, S0 — выключить).
# Температуру и уставку прошивка шлёт в пакете send 2 (×100): поля 0 и 2.
BED_BOARD = 2                   # нагреватель и NTC — на плате L (выход BED, вход TB)
BED_TEMP_MIN, BED_TEMP_MAX, BED_TEMP_DEFAULT = 20, 45, 37

# ── Рабочая зона для превью, мм ────────────────────────────────────────
BED_W_MM, BED_H_MM = 200.0, 160.0
BED_DIAMETER_MM = 120           # для совместимости с превью генератора

# ── Печатающие головки ─────────────────────────────────────────────────
# board — плата; z / e — номер мотора на плате (M587 I<n>); servo — номер сервопривода
# зажима шприца на этой плате (M577 I<n>); pitch — где сопло относительно головки 1
# на каретке (X, Y), мм — только для превью копий, точные смещения даёт калибровка.
HEADS = [
    {"name": "Головка 1", "board": "num2", "z": 2, "e": 3, "servo": 0, "pitch": (0.0, 0.0)},
    {"name": "Головка 2", "board": "num2", "z": 4, "e": 5, "servo": 1, "pitch": (30.0, 0.0)},
    {"name": "Головка 3", "board": "num2", "z": 6, "e": 7, "servo": 2, "pitch": (60.0, 0.0)},
    {"name": "Головка 4", "board": "num1", "z": 2, "e": 3, "servo": 0, "pitch": (90.0, 0.0)},
    {"name": "Головка 5", "board": "num1", "z": 4, "e": 5, "servo": 1, "pitch": (120.0, 0.0)},
    {"name": "Головка 6", "board": "num1", "z": 6, "e": 7, "servo": 2, "pitch": (150.0, 0.0)},
]
N_HEADS = len(HEADS)
# Зажим шприца: положения «закрыто / открыто» задаются в settings_printer.json шлюза
# (servo_close_pos / servo_open_pos по головкам); пульт шлёт main M625 <головка 0..5> <1|0>,
# шлюз двигает сервоприводы по одному с паузой servo_gap_ms (SG90 при старте тянут ток).

SYRINGE_VOLUMES = [1, 3, 5, 10]
SYRINGE_DIAMETERS = {1: 4.78, 3: 8.66, 5: 12.06, 10: 14.50}   # внутренний диаметр (BD Luer-Lok), мм

MATERIALS = [
    "—",
    "Collagen Viscoll 80 мг/мл",
    "Альгинат натрия",
    "GelMA",
    "Желатин",
    "Pluronic F-127",
]

# Home (кнопки «⌂ Home»): X, Y и Z только выбранных головок. Стол — своей кнопкой на странице
# «Стол и гидравлика»; True — базировать его и в общем Home (как было раньше).
HOME_TABLE = False
# Плата 2: Z головок 1–3 при Home — каждая своей командой M587 I<z> H, а не M589 X K Q. Её прошивка
# (без K/Q) на M589 X базирует все Z, а затем стол. False — когда плату 2 перепрошьют.
HOME_BOARD2_PER_MOTOR = True

# ── Стол (плата 2, порты X и Y платы): два мотора, всегда вместе ────────
# Стол только убирается и возвращается (в печати не участвует, слова A/B в G-коде шлюз
# пропускает). Положения «рабочее» и «убран» — в settings_printer.json шлюза
# (table_work_mm, table_away_mm); команды шлюза: M653 W | A | <мм>, M654 — базирование.
TABLE_AXES = [
    {"key": "A", "name": "Стол, мотор 1", "board": "num2", "motor": 0, "min": -1000.0, "max": 1000.0},
    {"key": "B", "name": "Стол, мотор 2", "board": "num2", "motor": 1, "min": -1000.0, "max": 1000.0},
]
TABLE_UNIT = "мм"
# Прижим стола: серво 3 и 4 платы 2 (M577 I<n> V<положение>). Единицы — как в settings_printer.json
# (table_clamp_close_pos / table_clamp_open_pos): 1 ед. = 10 мкс импульса, 150 ≈ середина.
TABLE_CLAMP_BOARD = "num2"
TABLE_CLAMP_SERVOS = [3, 4]
TABLE_CLAMP_MIN, TABLE_CLAMP_MAX = 50, 250
TABLE_CLAMP_STEPS = [1, 2, 5, 10]
TABLE_SPEED_MIN, TABLE_SPEED_MAX, TABLE_SPEED_DEFAULT = 1.0, 100.0, 20.0  # мм/с (ручное движение)
TABLE_STEPS = [0.1, 1.0, 5.0, 10.0, 50.0, 100.0]                          # шаг, мм

# ── Гидравлика: реле клапанов и насосов ───────────────────────────────
# Каналы — выходы плат (M581 A<0|255> I<выход>). Состав уточнится; меняется здесь.
# Модуль реле на плате 2 (входы IN1..IN4 = реле 0..3 прошивки, num2 M579 I<реле> S<1|0>).
HYDRAULICS = [
    {"name": "Насос 1", "board": 2, "pin": 0, "kind": "pump"},
    {"name": "Насос 2", "board": 2, "pin": 1, "kind": "pump"},
    {"name": "Клапан 1", "board": 2, "pin": 2, "kind": "valve"},
    {"name": "Клапан 2", "board": 2, "pin": 3, "kind": "valve"},
]

# ── Подсветка и обдув (плата 2) ─────────────────────────────────────────
# Лента RGB 12 В: R, G, B — выходы FAN1, FAN2, FAN3 (num2 M581 I1..I3 A0..255).
# Вентиляторы: питание — FAN4 и FAN5 (M581 I4 и I6), скорость — общий ШИМ 25 кГц (M581 I8).
LIGHT_BOARD = 2
RGB_OUTPUTS = (1, 2, 3)
FAN_POWER_OUTPUTS = (4, 6)
FAN_SPEED_OUTPUT = 8
RGB_PRESETS = [
    ("Выкл", (0, 0, 0)), ("Белый", (255, 255, 255)), ("Тёплый", (255, 140, 40)),
    ("Красный", (255, 0, 0)), ("Зелёный", (0, 255, 0)), ("Синий", (0, 0, 255)),
]
LIGHT_LEVELS = [10, 25, 50, 75, 100]       # яркость, %
FAN_SPEEDS = [20, 40, 60, 80, 100]         # скорость вентиляторов, %

# ── Ручное перемещение сопла ───────────────────────────────────────────
JOG_SPEED_MIN, JOG_SPEED_MAX, JOG_SPEED_DEFAULT = 0.1, 80.0, 10.0   # мм/с (M610): XY и Z выбранных головок
# Home: скорость поиска концевиков Z, мм/с. Плата задаёт её делителем частоты шагов (M589 X<делитель>):
# шаги/с = 104616 / (делитель + 1); X и Y после Z ищутся с тем же делителем, то есть быстрее во столько раз,
# во сколько у них меньше шагов на мм (80 против 400 — в 5 раз). Прежний делитель 12 ≈ 20 мм/с по Z.
HOME_SPEED_MIN, HOME_SPEED_MAX, HOME_SPEED_DEFAULT = 0.5, 20.0, 5.0
JOG_STEPS = [0.01, 0.1, 0.5, 1.0, 5.0, 10.0, 20.0]
Z_TRAVEL_HOLD = 100.0           # «пока держишь» для одной Z: ход заведомо больше, стоп — S0
Z_SPEED_DEFAULT = 5.0           # мм/с, Z одной головки
Z_GROUP_SPEED_MAX = 10.0        # мм/с: Z выбранных головок на «Ручном» — не быстрее (скорость — поле «Скорость»)

# ── Ручная экструзия ───────────────────────────────────────────────────
EXTRUDE_RATE_MIN, EXTRUDE_RATE_MAX, EXTRUDE_RATE_DEFAULT = 0.001, 60.0, 0.1   # мл/мин
# Предел скорости поршня, мм/с: мотор E — 1600 шагов/мм, 10 мм/с = 16 000 шагов/с. Больший расход
# упирается в этот предел (для шприца 1 мл — около 10 мл/мин, 5 мл — около 68 мл/мин)
EXTRUDE_PISTON_MAX_MM_S = 10.0
EXTRUDE_RATE_STEP = 0.01
EXTRUDE_RATE_PRESETS = [0.1, 0.5, 1.0, 5.0, 10.0, 30.0]
EXTRUDE_VOLUMES_UL = [1, 5, 10, 50, 100, 500, 1000]

# ── Коэффициенты печати (M618 скорость, M617 подача), % ───────────────
FACTOR_MIN, FACTOR_MAX, FACTOR_STEP = 10, 340, 5

# ── Подложки и G54 ─────────────────────────────────────────────────────
G54_INDEX = {
    "petri35": 0, "petri60": 1, "petri90": 2,
    "plate6": 3, "plate12": 4, "plate24": 5, "plate48": 6, "plate96": 7,
}


def mask_of(heads) -> int:
    """Головки (номера 1..6) → маска: бит 0 — головка 1."""
    m = 0
    for h in heads:
        if 1 <= int(h) <= N_HEADS:
            m |= 1 << (int(h) - 1)
    return m


def heads_of(mask: int) -> list[int]:
    """Маска → номера головок 1..6."""
    return [i + 1 for i in range(N_HEADS) if mask >> i & 1]


def mask_text(mask: int) -> str:
    h = heads_of(mask)
    return ", ".join(str(x) for x in h) if h else "нет"


@dataclass
class HeadSettings:
    syringe_ml: int = 5
    material: str = "—"


@dataclass
class UserSettings:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    demo: bool = False
    bed_setpoint: int = BED_TEMP_DEFAULT
    heads: list = field(default_factory=lambda: [HeadSettings() for _ in HEADS])
    print_mask: int = 0b000111      # какие головки печатают (M650)
    last_dir: str = ""
    theme: str = "light"
    # печать
    autocalibration: bool = True    # M641: печатать в AUTO (смещения из калибровки лазером)
    speed_pct: int = 100            # M618
    flow_pct: int = 100             # M617
    # ручное
    jog_speed: float = JOG_SPEED_DEFAULT
    jog_step: float = 1.0
    jog_mode: str = "hold"          # "hold" — пока держишь, "step" — на шаг
    home_speed: float = HOME_SPEED_DEFAULT   # скорость Home по Z, мм/с
    z_mode: str = "all"             # Z на «Ручном»: "all" — выбранные головки вместе, "one" — одна
    extrude_rate: float = EXTRUDE_RATE_DEFAULT
    extrude_mode: str = "hold"      # "hold" / "volume"
    extrude_volume: float = 10.0    # мкл
    # стол
    table_speed: float = TABLE_SPEED_DEFAULT
    table_step: float = 5.0
    # шлюз
    gateway_path: str = ""
    printer_settings_path: str = ""
    gateway_autostart: bool = True
    gateway_stop_on_exit: bool = True
    password: dict = field(default_factory=dict)

    @classmethod
    def load(cls) -> "UserSettings":
        s = cls()
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return s
        for k, v in raw.items():
            if k == "heads":
                heads = []
                for h in v if isinstance(v, list) else []:
                    try:
                        heads.append(HeadSettings(**h))
                    except TypeError:
                        heads.append(HeadSettings())
                heads = heads[:N_HEADS]
                while len(heads) < N_HEADS:
                    heads.append(HeadSettings())
                s.heads = heads
            elif hasattr(s, k):
                setattr(s, k, v)
        s.print_mask = int(s.print_mask) & ((1 << N_HEADS) - 1)
        return s

    def save(self) -> None:
        data = asdict(self)
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError:
            pass

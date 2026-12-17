"""Протокол обмена с шлюзом tcp_to_udp_membraneprinter и платами.

Формат отправки: "<адресат> <команда>", адресат — main (сам шлюз) / num1 / num2 (платы).
Команда без адресата шлюзом не исполняется.

Основа — протокол шлюза Fabion (tcp_to_udp_fabion → tcp_to_udp_membraneprinter): команды
M587/M577/M589/M140 плат и M596–M643 шлюза. Для мембранного принтера в шлюз добавлены
(Membrane.cs, MembraneGateway.cs; полное описание — PROTOCOL.md):
  M650 <маска>        — какие головки печатают (бит 0 — головка 1);
  M631 <n>            — калибровка высоты сопла головки n лазером (0 — все выбранные);
                        в шлюзе Fabion M631 без номера калибровал XYZ активного шприца;
  M651 <n> <dz>       — задать поправку Z головки n вручную, мм;
  M652                — прислать поправки (ответ строкой «off …»);
  G1 A… B…            — поворот стола в программе; хвост st2 с A, B, Z4–Z6, E4–E6.

Телеметрия: строки «st1 …» и «st2 …» (см. parse_state_line) и «off …» (parse_offsets_line).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

from . import config

AXIS_NAMES = {
    1: ["X", "Y", "Z1", "E1", "Z2", "E2", "Z3", "E3"],
    2: ["A", "B", "Z4", "E4", "Z5", "E5", "Z6", "E6"],
}


# ─────────────────────────── Команды ───────────────────────────
class Cmd:
    # ── Ручное перемещение каретки (удержание кнопки) ──
    # Шлюз: M611 <n> — отрезок 100 мм от текущей точки по направлению n
    # (0:+X 1:-X 2:+Y 3:-Y 4:+Z 5:-Z) со скоростью M610. Z двигает все головки из маски M650.
    # Пока каретка движется, новый M611 шлюз не принимает — перед ним остановка M597 2.
    JOG_STOP = "main M597 2"

    @staticmethod
    def jog_start(code: int) -> list[str]:
        return ["main M597 2", f"main M611 {int(code)}"]

    @staticmethod
    def jog_speed(mm_s: float) -> str:
        return f"main M610 {float(mm_s):.2f}"

    @staticmethod
    def jog_step(axis: str, dist: float, mm_s: float) -> list[str]:
        """Перемещение на dist мм программой в текущей СК (M640 2 — ноль там, где каретка)."""
        return ["main M597 2", "main M640 2", "main M598 0",
                f"main M596 G1 {axis.upper()}{dist:.3f} F{mm_s * 60:.0f}", "main M597 0"]

    # ── Отдельный мотор платы: M587 I<мотор> M<скорость> S<ход> / S0 стоп / H поиск нуля ──
    @staticmethod
    def motor_speed(board: str, motor: int, speed: float) -> str:
        return f"{board} M587 I{int(motor)} M{float(speed):.5f}"

    @staticmethod
    def motor_move(board: str, motor: int, dist: float) -> str:
        return f"{board} M587 I{int(motor)} S{float(dist):.4f}"

    @staticmethod
    def motor_stop(board: str, motor: int) -> str:
        return f"{board} M587 I{int(motor)} S0"

    @staticmethod
    def motor_home(board: str, motor: int) -> str:
        return f"{board} M587 I{int(motor)} H"

    # ── Z и поршень одной головки ──
    @staticmethod
    def head_z(n: int, dist: float, speed: float) -> list[str]:
        h = config.HEADS[n - 1]
        return [Cmd.motor_speed(h["board"], h["z"], speed), Cmd.motor_move(h["board"], h["z"], dist)]

    @staticmethod
    def head_z_stop(n: int) -> str:
        h = config.HEADS[n - 1]
        return Cmd.motor_stop(h["board"], h["z"])

    @staticmethod
    def head_e(n: int, dist: float, speed: float) -> list[str]:
        h = config.HEADS[n - 1]
        return [Cmd.motor_speed(h["board"], h["e"], speed), Cmd.motor_move(h["board"], h["e"], dist)]

    @staticmethod
    def head_e_stop(n: int) -> str:
        h = config.HEADS[n - 1]
        return Cmd.motor_stop(h["board"], h["e"])

    # ── Зажим шприца ──
    @staticmethod
    def servo(board: str, index: int, angle: float) -> str:
        """Угол 0..180° → ширина импульса в тактах прошивки (M577 V — такты управления)."""
        us = config.SERVO_US_MIN + max(0.0, min(180.0, float(angle))) / 180.0 * (config.SERVO_US_MAX - config.SERVO_US_MIN)
        return f"{board} M577 I{int(index)} V{round(us * config.CONTROL_HZ / 1e6)}"

    @staticmethod
    def clamp(n: int, closed: bool) -> str:
        h = config.HEADS[n - 1]
        return Cmd.servo(h["board"], h["servo"], config.SERVO_CLOSED if closed else config.SERVO_OPEN)

    # ── Какие головки печатают ──
    @staticmethod
    def print_mask(mask: int) -> str:
        return f"main M650 {int(mask)}"

    # ── Калибровка высоты сопел лазером (луч вдоль X) ──
    @staticmethod
    def calibrate(n: int = 0) -> str:
        """n — головка 1..6; 0 — все выбранные по очереди."""
        return f"main M631 {int(n)}"

    @staticmethod
    def set_offset(n: int, dz: float) -> str:
        return f"main M651 {int(n)} {float(dz):.4f}"

    REQUEST_OFFSETS = "main M652"

    # ── Поворотный стол ──
    @staticmethod
    def table_step(axis: dict, deg: float, speed: float) -> list[str]:
        return [Cmd.motor_speed(axis["board"], axis["motor"], speed),
                Cmd.motor_move(axis["board"], axis["motor"], deg)]

    @staticmethod
    def table_stop(axis: dict) -> str:
        return Cmd.motor_stop(axis["board"], axis["motor"])

    @staticmethod
    def table_home(axis: dict) -> str:
        return Cmd.motor_home(axis["board"], axis["motor"])

    @staticmethod
    def table_goto(a: float | None, b: float | None, speed: float) -> list[str]:
        """Повернуть стол в абсолютное положение — программой из одной строки G1 A… B…."""
        words = (f" A{a:.3f}" if a is not None else "") + (f" B{b:.3f}" if b is not None else "")
        return ["main M597 2", "main M598 0", f"main M596 G1{words} F{speed * 60:.0f}", "main M597 0"]

    # ── Термостол (только нагрев, Marlin M140) ──
    @staticmethod
    def bed_temp(t: int) -> str:
        """Уставка стола; 0 — нагрев выключен."""
        return f"num{config.BED_BOARD} M140 S{int(t)}"

    # ── Выходы плат: num<плата> M581 A<0..255> I<выход> — реле гидравлики ──
    @staticmethod
    def pwm(board: int, pin: int, value: int) -> str:
        return f"num{int(board)} M581 A{int(value)} I{int(pin)}"

    @staticmethod
    def relay(ch: dict, on: bool) -> str:
        return Cmd.pwm(ch["board"], ch["pin"], 255 if on else 0)

    # ── Программа ──
    PROGRAM_PREPARE = ["main M598 0"]

    @staticmethod
    def program_line(line: str) -> str:
        return f"main M596 {line}"

    PROGRAM_START = "main M597 0"
    PROGRAM_STOP = "main M700"
    STOP_ALL = "main M700"

    # ── Базирование, нулевая точка, настройки ──
    # X12 — делитель скорости поиска концевиков (как G28 в шлюзе): сначала все Z, затем X, Y / A, B
    HOME = ["num1 M589 X12", "num2 M589 X12"]
    MOVE_TO_ZERO = "main M615"
    LOAD_SETTINGS = "main M614"
    SET_ZERO = "main M612 0 0 0 0 1 1 1 1"

    @staticmethod
    def set_position(x: float, y: float, z: float) -> str:
        return f"main M612 {x:.4f} {y:.4f} {z:.4f} 0 1 1 1 0"

    @staticmethod
    def extrusion_factor(percent: int) -> str:
        return f"main M617 {int(percent)}"

    @staticmethod
    def speed_factor(percent: int) -> str:
        return f"main M618 {int(percent)}"

    @staticmethod
    def autocalibration(on: bool) -> str:
        """M641 1 — печатать в AUTO (поправки калибровки + подложка G54), 0 — в MANUAL."""
        return f"main M641 {1 if on else 0}"

    @staticmethod
    def coord_system(n: int) -> str:
        """M640: 0 MANUAL, 1 AUTO, 2 CURRENT, 3 INTERNAL."""
        return f"main M640 {int(n)}"

    @staticmethod
    def plate(i: int) -> str:
        return f"main M637 {int(i)}"


def emergency_stop_sequence() -> list[str]:
    """M700 — остановка программы в шлюзе; «M589 S» на обе платы — напрямую,
    чтобы оси встали, даже если шлюз занят. Нагрев выключает вызывающий код."""
    return [Cmd.STOP_ALL, "num1 M589 S", "num2 M589 S"]


def stop_sequence() -> list[str]:
    """«Стоп»: программа и движение. Шлюз Fabion по M700 останавливает только плату 1,
    поэтому плате 2 (Z4–Z6, E4–E6, стол) — своя команда."""
    return [Cmd.STOP_ALL, "num2 M589 S"]


# ─────────────────────────── Телеметрия ───────────────────────────
# Строка прошивки (string_periphery.cpp, StringPeriphery::state_cur):
#   stN <N> <ring_max> <send> <флаги> v… [0 0 0 — у платы без KINEMATIK]
#   флаги — 5 цифр: моторы платы движутся · моторы кольцевого буфера движутся ·
#           идёт программа из буфера · пауза G4 · ждём температуру.
#   send 0 (9 полей): калибровка · лазеры (2 цифры) · концевики (8 цифр) · температура ×100 ·
#           счётчик · поиск сопла (3 цифры) · датчики (8) · программные концевики (8) ·
#           «Z E стадия базирования» (3 цифры)
#   send 1 (8): положение 8 моторов в шагах
#   send 2 (3): стол ×100 · уставка шприца ×100 · уставка стола ×100
#   send 3 (8): оставшиеся шаги; send 4 (8): датчики
# Хвост от шлюза к st1:
#   « mmmmmm xc yc zc xm ym zm xt yt zt СК Z1 Z2 Z3 E1 E2 E3»
#   mmmmmm — 6 цифр: головка 1..6 печатает (1) или нет (0); у шлюза Fabion здесь «0000t»
#   (5 цифр, t — активный шприц 0..2) — тоже разбирается.
# Хвост от шлюза к st2: « A B Z4 Z5 Z6 E4 E5 E6» — градусы и мм.
# Числа — с точкой или запятой (локаль ПК шлюза).

VALUE_COUNT = {0: 9, 1: 8, 2: 3, 3: 8, 4: 8}
SEND_NAMES = {0: "состояние", 1: "положение", 2: "температура", 3: "шаги", 4: "датчики"}

COORD_SYSTEMS = {
    "MANUAL": "Ручная (ноль оператора)",
    "AUTO": "Авто (калибровка + подложка)",
    "INTERNAL": "Машинная",
    "CURRENT": "Текущая (от точки старта)",
}
COORD_SYSTEMS_SHORT = {"MANUAL": "Ручная", "AUTO": "Авто", "INTERNAL": "Машинная", "CURRENT": "Текущая"}


def coord_system_short(code: str) -> str:
    return COORD_SYSTEMS_SHORT.get(code, code or "—")


def coord_system_name(code: str) -> str:
    return COORD_SYSTEMS.get(code, code or "—")


@dataclass
class BoardState:
    board: int = 0
    line_num: int = 0
    ring_counter: int = 0
    # флаги
    moving: int = 0
    moving_kinem: int = 0
    ring_buf_en: int = 0
    waiting_time: int = 0
    waiting_temp: int = 0
    # send 0
    lasers: str = ""           # «1» — луч цел (первая цифра — лазер калибровки сопел)
    endstops: list = field(default_factory=lambda: [0] * 8)
    home_stage: int = 0        # стадия базирования (0 — не идёт)
    # send 2
    bed_temp: float = 0.0
    bed_setpoint: float = 0.0
    # send 1 / 3
    pos_steps: list = field(default_factory=lambda: [0] * 8)
    steps_left: list = field(default_factory=lambda: [0] * 8)
    # хвост от шлюза
    has_xyz: bool = False
    x: float = 0.0             # текущая СК
    y: float = 0.0
    z: float = 0.0
    mx: float = 0.0            # машина
    my: float = 0.0
    mz: float = 0.0
    tx: float = 0.0            # система печати (MANUAL/AUTO)
    ty: float = 0.0
    tz: float = 0.0
    coord_sys: str = ""
    mask: int = -1             # головки, которые печатают; -1 — шлюз не сообщает
    heads_z: list = field(default_factory=lambda: [None] * 3)   # Z головок этой платы, мм
    heads_e: list = field(default_factory=lambda: [None] * 3)   # E головок этой платы, мм
    table: list = field(default_factory=lambda: [None, None])   # A, B (только st2), °

    def copy(self) -> "BoardState":
        return copy.deepcopy(self)

    def laser(self) -> bool | None:
        """Луч лазера калибровки: True — цел, False — перекрыт соплом, None — нет данных."""
        return None if not self.lasers[:1].isdigit() else self.lasers[0] == "1"


def _num(tok: str) -> float:
    return float(tok.replace(",", "."))


def _digits(tok: str, n: int) -> list[int]:
    out = [int(c) for c in tok[:n] if c.isdigit()]
    return out + [0] * max(0, n - len(out))


def _floats(tokens: list[str]) -> list[float] | None:
    try:
        return [_num(t) for t in tokens]
    except ValueError:
        return None


def parse_state_line(line: str, prev: BoardState | None) -> BoardState | None:
    idx = line.find("st")
    if idx < 0:
        return None
    tokens = line[idx:].replace("'", " ").split()
    head = tokens[0] if tokens else ""
    try:
        board = int(head[2:3])
    except ValueError:
        return None
    rest = head[3:]
    values = ([rest] if rest else []) + tokens[1:]
    if len(values) < 5:
        return None
    flags = values[3]
    if len(flags) != 5 or not flags.isdigit():
        return None
    st = prev.copy() if prev else BoardState()
    st.board = board
    try:
        st.line_num = int(values[0])
        st.ring_counter = int(values[1])
        send = int(values[2])
    except ValueError:
        return None
    n = VALUE_COUNT.get(send)
    if n is None or len(values) < 4 + n:
        return None
    st.moving, st.moving_kinem, st.ring_buf_en, st.waiting_time, st.waiting_temp = _digits(flags, 5)
    v = values[4:4 + n]
    try:
        if send == 0:
            st.lasers = v[1]
            st.endstops = _digits(v[2], 8)
            st.home_stage = int(v[8][-1]) if v[8][-1:].isdigit() else 0
        elif send == 1:
            st.pos_steps = [int(_num(t)) for t in v]
        elif send == 2:
            st.bed_temp = _num(v[0]) / 100.0
            st.bed_setpoint = _num(v[2]) / 100.0
        elif send == 3:
            st.steps_left = [int(_num(t)) for t in v]
    except (ValueError, IndexError):
        return None
    tail = values[4 + n:]
    if board != 1 and tail[:3] == ["0", "0", "0"]:
        tail = tail[3:]                      # у платы без KINEMATIK прошивка дописывает «0 0 0»
    if board == 1:
        _parse_tail1(st, tail)
    elif board == 2:
        _parse_tail2(st, tail)
    return st


def _parse_tail1(st: BoardState, tail: list[str]):
    if len(tail) < 10 or not tail[0].isdigit():
        return
    m = tail[0]
    if len(m) == config.N_HEADS:
        st.mask = sum(1 << i for i, c in enumerate(m) if c == "1")
    elif len(m) == 5:                         # шлюз Fabion: «0000t», t — активный шприц 0..2
        st.mask = 1 << int(m[-1])
    c = _floats(tail[1:10])
    if c is None:
        return
    st.x, st.y, st.z, st.mx, st.my, st.mz, st.tx, st.ty, st.tz = c
    st.has_xyz = True
    if len(tail) >= 11:
        st.coord_sys = tail[10]
    ze = _floats(tail[11:17]) if len(tail) >= 17 else None
    if ze:
        st.heads_z, st.heads_e = ze[:3], ze[3:6]


def _parse_tail2(st: BoardState, tail: list[str]):
    f = _floats(tail[:8]) if len(tail) >= 8 else None
    if f:
        st.table = f[:2]
        st.heads_z, st.heads_e = f[2:5], f[5:8]


def parse_offsets_line(line: str) -> tuple[list[float], int] | None:
    """«off dz1 … dz6 <маска откалиброванных>» → (поправки Z, маска)."""
    tok = line.split()
    if len(tok) < 1 + config.N_HEADS or tok[0] != "off":
        return None
    f = _floats(tok[1:1 + config.N_HEADS])
    if f is None:
        return None
    mask = 0
    if len(tok) > 1 + config.N_HEADS and tok[1 + config.N_HEADS].isdigit():
        mask = int(tok[1 + config.N_HEADS])
    return f, mask


def format_state_line(board: int, send: int, vals: list, line_num: int = 0, ring: int = 0,
                      flags: str = "00000", tail: list | None = None, comma: bool = False) -> str:
    """Строка в формате прошивки (+ хвост шлюза) — для симулятора и тестов."""
    n = VALUE_COUNT[send]
    vals = list(vals) + [0] * (n - len(vals))
    s = f"st{board} {line_num} {ring} {send} {flags} " + " ".join(str(v) for v in vals[:n])
    if board != 1:
        s += " 0 0 0"
    if tail:
        t = " ".join(f"{round(x, 4):g}" if isinstance(x, float) else str(x) for x in tail)
        s += " " + (t.replace(".", ",") if comma else t)
    return s

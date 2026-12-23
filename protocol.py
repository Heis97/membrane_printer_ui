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
  M623                — базирование обеих плат;
  M624 <0..5>         — захват шприца головки (каретка поршня до концевика штока, затем серво);
  M625 <0..5|-1> <1|0> — серво зажима головки (−1 — все), шлюз двигает их по одному;
  M626 [0..5]         — базирование каретки поршня головки (без номера — выбранных);
  M653 W | A | <мм>   — стол (оба мотора платы 2): рабочее положение / убрать / в положение;
  M654                — базирование стола.
Хвост st2: два мотора стола (мм), Z4–Z6, E4–E6 — по номерам головок.
По схеме: плата 1 — X, Y, головки 4–6; плата 2 — стол, головки 1–3.

Телеметрия: строки «st1 …» и «st2 …» (см. parse_state_line) и «off …» (parse_offsets_line).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

from . import config

AXIS_NAMES = {
    1: ["X", "Y", "Z4", "E4", "Z5", "E5", "Z6", "E6"],
    2: ["Стол 1", "Стол 2", "Z1", "E1", "Z2", "E2", "Z3", "E3"],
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
    def heads_z(mask: int, dist: float, speed: float) -> list[str]:
        """Z всех головок маски на dist мм от их текущих положений: сначала скорости, затем ходы —
        моторы трогаются почти одновременно. Взаимное положение головок не меняется."""
        hs = [config.HEADS[n - 1] for n in config.heads_of(mask)]
        return ([Cmd.motor_speed(h["board"], h["z"], speed) for h in hs] +
                [Cmd.motor_move(h["board"], h["z"], dist) for h in hs])

    @staticmethod
    def heads_z_stop(mask: int) -> list[str]:
        return [Cmd.motor_stop(config.HEADS[n - 1]["board"], config.HEADS[n - 1]["z"]) for n in config.heads_of(mask)]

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

    # ── Зажим шприца (через шлюз: положения из его настроек, серво — по одному) ──
    @staticmethod
    def clamp(n: int, closed: bool) -> str:
        """n — головка 1..6; 0 — все шесть."""
        return f"main M625 {int(n) - 1} {1 if closed else 0}"

    @staticmethod
    def grip(n: int) -> str:
        """Захват шприца головки n: поршень до концевика штока, затем серво зажимает (делает плата)."""
        return f"main M624 {int(n) - 1}"

    @staticmethod
    def piston_home(n: int = 0) -> str:
        """Базирование каретки поршня головки n (0 — всех выбранных)."""
        return f"main M626 {int(n) - 1}" if n else "main M626"

    # ── Какие головки печатают ──
    @staticmethod
    def print_mask(mask: int) -> str:
        """Выбор головок без движения: по Z шлюз выровняет их перед первым перемещением."""
        return f"main M650 {int(mask)} 0"

    # ── Калибровка высоты сопел лазером (луч вдоль X) ──
    @staticmethod
    def calibrate(n: int = 0) -> str:
        """n — головка 1..6; 0 — все выбранные по очереди."""
        return f"main M631 {int(n)}"

    @staticmethod
    def set_offset(n: int, dz: float) -> str:
        return f"main M651 {int(n)} {float(dz):.4f}"

    REQUEST_OFFSETS = "main M652"

    # ── Расстояние «луч → стол» каждой головки (луч не параллелен столу) ──
    @staticmethod
    def table_touch(n: int) -> str:
        """Запомнить: сопло головки n сейчас касается стола (шлюз берёт её текущую Z)."""
        return f"main M656 {int(n)}"

    @staticmethod
    def set_table_dz(n: int, mm: float) -> str:
        return f"main M656 {int(n)} {float(mm):.4f}"

    # ── Стол: два мотора платы 2 — вместе или по отдельности ──
    # motors — индексы в config.TABLE_AXES (0, 1); None — оба. Команды идут прямо на плату
    # (M587), сначала скорость всем, затем движение всем — моторы стартуют одновременно.
    @staticmethod
    def _table_axes(motors=None) -> list[dict]:
        return [a for k, a in enumerate(config.TABLE_AXES) if motors is None or k in motors]

    @staticmethod
    def table_step(dist: float, speed: float, motors=None) -> list[str]:
        """Моторы стола на dist мм (относительно)."""
        ax = Cmd._table_axes(motors)
        return ([Cmd.motor_speed(a["board"], a["motor"], speed) for a in ax] +
                [Cmd.motor_move(a["board"], a["motor"], dist) for a in ax])

    @staticmethod
    def table_motor_goto(mm: float, speed: float, motors=None) -> list[str]:
        """Моторы стола в положение mm (M587 I<n> P<мм>)."""
        ax = Cmd._table_axes(motors)
        return ([Cmd.motor_speed(a["board"], a["motor"], speed) for a in ax] +
                [f"{a['board']} M587 I{int(a['motor'])} P{float(mm):.4f}" for a in ax])

    @staticmethod
    def table_motor_home(speed: float, motors=None) -> list[str]:
        """Базирование моторов стола: каждый до своего концевика, все одновременно."""
        ax = Cmd._table_axes(motors)
        return ([Cmd.motor_speed(a["board"], a["motor"], speed) for a in ax] +
                [Cmd.motor_home(a["board"], a["motor"]) for a in ax])

    @staticmethod
    def table_stop(motors=None) -> list[str]:
        return [Cmd.motor_stop(a["board"], a["motor"]) for a in Cmd._table_axes(motors)]

    TABLE_HOME = "main M654"
    TABLE_WORK = "main M653 W"
    TABLE_AWAY = "main M653 A"

    @staticmethod
    def table_goto(mm: float) -> str:
        return f"main M653 {float(mm):.3f}"

    # ── Термостол (только нагрев, Marlin M140) ──
    @staticmethod
    def bed_temp(t: int) -> str:
        """Уставка стола; 0 — нагрев выключен."""
        return f"num{config.BED_BOARD} M140 S{int(t)}"

    # ── Выходы плат: num<плата> M581 A<0..255> I<выход> — ШИМ (лента, вентиляторы) ──
    @staticmethod
    def pwm(board: int, pin: int, value: int) -> str:
        return f"num{int(board)} M581 A{int(max(0, min(255, value)))} I{int(pin)}"

    # ── Реле гидравлики: num<плата> M579 I<реле 0..3> S<1|0> ──
    @staticmethod
    def relay(ch: dict, on: bool) -> str:
        return f"num{int(ch['board'])} M579 I{int(ch['pin'])} S{1 if on else 0}"

    # ── Подсветка и вентиляторы платы 2 ──
    @staticmethod
    def rgb(r: int, g: int, b: int, level: int = 100) -> list[str]:
        k = max(0, min(100, level)) / 100.0
        return [Cmd.pwm(config.LIGHT_BOARD, o, round(v * k)) for o, v in zip(config.RGB_OUTPUTS, (r, g, b))]

    @staticmethod
    def fans(on: bool) -> list[str]:
        return [Cmd.pwm(config.LIGHT_BOARD, o, 255 if on else 0) for o in config.FAN_POWER_OUTPUTS]

    @staticmethod
    def fan_speed(percent: int) -> str:
        return Cmd.pwm(config.LIGHT_BOARD, config.FAN_SPEED_OUTPUT, round(max(0, min(100, percent)) * 2.55))

    # ── Серво напрямую: M577 I<серво> V<положение, ед. = 10 мкс> ──
    @staticmethod
    def servo_set(board: str, servo: int, value: int) -> str:
        return f"{board} M577 I{int(servo)} V{int(value)}"

    # ── Прижим поворотного стола (серво 3 и 4 платы 2, через шлюз) ──
    TABLE_CLAMP = "main M655 1"
    TABLE_RELEASE = "main M655 0"

    # ── Программа ──
    PROGRAM_PREPARE = ["main M598 0"]

    @staticmethod
    def program_line(line: str) -> str:
        return f"main M596 {line}"

    PROGRAM_START = "main M597 0"
    PROGRAM_STOP = "main M700"
    STOP_ALL = "main M700"

    # ── Базирование, нулевая точка, настройки ──
    # X<делитель> — скорость поиска концевиков (шаги/с = STEP_FREQ / (делитель + 1)): сначала Z, затем моторы 0 и 1.
    # K<маска> — только Z этих моторов платы (бит n = мотор n), Q0 — моторы 0/1 не базировать.
    HOME_ALL = ["num1 M589 X12", "num2 M589 X12"]       # все Z обеих плат, X, Y и стол

    STEP_FREQ = 104616.18                               # частота прерывания шагов платы, Гц

    @staticmethod
    def home_divider(speed_z: float, z_steps_per_mm: float = 400.0) -> int:
        """Делитель M589 X для скорости поиска speed_z (мм/с) мотором Z с z_steps_per_mm шагов/мм."""
        sps = max(1.0, float(speed_z) * float(z_steps_per_mm))
        return max(1, int(round(Cmd.STEP_FREQ / sps)) - 1)

    @staticmethod
    def home_all(div: int = 12) -> list[str]:
        return [f"num1 M589 X{int(div)}", f"num2 M589 X{int(div)}"]

    @staticmethod
    def home(mask: int, div: int = 12) -> list[str]:
        """Базирование X, Y и Z только выбранных головок (mask — как M650, бит 0 — головка 1).
        Плата 1: Z её выбранных головок, затем X, Y (M589 X K Q). Плата 2: Z её выбранных головок —
        каждая своей командой M587 I<z> H (config.HOME_BOARD2_PER_MOTOR): прошивка платы 2 без K/Q
        после Z базировала бы ещё и стол. Стол — если config.HOME_TABLE (иначе у него своя кнопка)."""
        zm = {"num1": 0, "num2": 0}
        z2 = []
        for n in config.heads_of(mask):
            h = config.HEADS[n - 1]
            zm[h["board"]] |= 1 << int(h["z"])
            if h["board"] == "num2":
                z2.append(int(h["z"]))
        d = int(div)
        cmds = [f"num1 M589 X{d} K{zm['num1']} Q1"]
        if config.HOME_BOARD2_PER_MOTOR and not config.HOME_TABLE:
            cmds += [f"num2 M587 I{z} H" for z in z2]
        elif zm["num2"] or config.HOME_TABLE:
            cmds.append(f"num2 M589 X{d} K{zm['num2']} Q{1 if config.HOME_TABLE else 0}")
        return cmds
    MOVE_TO_ZERO = "main M615"
    LOAD_SETTINGS = "main M614"
    # ноль ручной СК в текущей точке; девятое число 1 — шлюз запоминает и Z каждой выбранной головки:
    # при печати в ручной СК каждая начинает со своей высоты, выставленной вручную
    SET_ZERO = "main M612 0 0 0 0 1 1 1 1 1"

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
    поэтому плате 2 (Z1–Z3, E1–E3, стол) — своя команда."""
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
# Хвост от шлюза к st2: « A B Z4 Z5 Z6 E4 E5 E6» — A, B — два мотора стола, всё в мм.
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
    lasers: str = ""           # уровни входов лазеров 0 и 1 (перекрыт — когда равен laser_blocked_level)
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
    table: list = field(default_factory=lambda: [None, None])   # два мотора стола (только st2), мм

    def copy(self) -> "BoardState":
        return copy.deepcopy(self)

    def laser(self, channel: int = 0, blocked_level: int = 1) -> bool | None:
        """Луч лазера калибровки на входе channel (0 — LASER_END1/PB6, 1 — LASER_END2/PB7):
        True — цел, False — перекрыт соплом, None — нет данных. Плата присылает уровень входа как есть:
        перекрыт — когда он равен laser_blocked_level (настройки шлюза)."""
        c = self.lasers[channel:channel + 1]
        return None if not c.isdigit() else int(c) != int(blocked_level)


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


def parse_offsets_line(line: str) -> tuple[list[float], int, list | None, int] | None:
    """«off dz1 … dz6 <маска откалиброванных> [t1 … t6 <маска измеренных>]» →
    (поправки Z, маска, расстояния «луч → стол» или None у старого шлюза, их маска)."""
    tok = line.split()
    n = config.N_HEADS
    if len(tok) < 1 + n or tok[0] != "off":
        return None
    f = _floats(tok[1:1 + n])
    if f is None:
        return None
    mask = 0
    if len(tok) > 1 + n and tok[1 + n].isdigit():
        mask = int(tok[1 + n])
    table, tmask = None, 0
    if len(tok) >= 2 + 2 * n:
        table = _floats(tok[2 + n:2 + 2 * n])
        if len(tok) > 2 + 2 * n and tok[2 + 2 * n].isdigit():
            tmask = int(tok[2 + 2 * n])
    return f, mask, table, tmask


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

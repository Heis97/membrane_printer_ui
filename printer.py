"""Связь с принтером: TCP к шлюзу tcp_to_udp или встроенный симулятор (демо).

- программа отправляется пачками только из целых строк (TCP_NODELAY) с паузой между пачками:
  шлюз разбирает поток по '\\n' и не склеивает строки, разорванные между TCP-пакетами;
- числа в программе — с точкой; координаты от шлюза разбираются и с точкой, и с запятой;
- телеметрия приходит сотни раз в секунду с каждой платы: она разбирается в фоновом потоке,
  а интерфейс обновляется не чаще 40 раз в секунду.
"""
from __future__ import annotations

import collections
import math
import queue
import random
import socket
import threading
import time

from PyQt5 import QtCore

from . import config
from .protocol import BoardState, Cmd, format_state_line, parse_offsets_line, parse_state_line

UPLOAD_BATCH = 10               # строк программы в одном TCP-пакете
UPLOAD_DELAY_S = 0.005          # пауза между пакетами программы
UI_PERIOD_MS = 25               # период обновления интерфейса (40 раз/с)
HOME_TIMEOUT_S = 180.0

# Пока идёт печать, эти команды не отправляются (motion_lock): они двигают каретку, головки,
# стол или подменяют программу / систему координат / набор головок — печать бы оборвалась.
# Разрешены: стоп (M700, M589 S), нагрев стола, реле гидравлики, коэффициенты M617/M618.
_LOCK_MAIN = ("M597 2", "M611", "M612", "M614", "M615", "M631", "M637", "M640", "M641",
              "M650", "M651", "M623", "M624", "M625", "M626", "M653", "M654", "M655", "M656")


def motion_command(cmd: str) -> bool:
    """Команда, которую нельзя отправлять во время печати."""
    parts = cmd.split()
    if len(parts) < 2:
        return False
    dest, rest = parts[0], " ".join(parts[1:])
    if dest == "main":
        return any(rest == k or rest.startswith(k + " ") for k in _LOCK_MAIN)
    if dest in ("num1", "num2"):
        if parts[1] in ("M587", "M577"):        # моторы и зажимы шприцев
            return not (parts[1] == "M587" and any(p == "S0" for p in parts[2:]))
        if parts[1] == "M589":
            return any(p[:1] == "X" for p in parts[2:])
    return False


class _TcpWorker(threading.Thread):
    """Фоновый поток: подключение, чтение телеметрии, отправка из очереди с паузами."""

    def __init__(self, link: "PrinterLink", host: str, port: int):
        super().__init__(daemon=True)
        self.link, self.host, self.port = link, host, port
        self.out_q: "queue.Queue[tuple[str, float, object]]" = queue.Queue()
        self._stop = threading.Event()
        self.sock: socket.socket | None = None

    def stop(self):
        self._stop.set()
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass

    def flush(self):
        while True:
            try:
                self.out_q.get_nowait()
            except queue.Empty:
                return

    def run(self):
        while not self._stop.is_set():
            try:
                self.sock = socket.create_connection((self.host, self.port), timeout=2.0)
                self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.sock.settimeout(0.005)
            except OSError:
                self.link._set_connected(False)
                self._stop.wait(config.RECONNECT_MS / 1000)
                continue
            self.link._set_connected(True)
            buf = ""
            next_send = 0.0
            try:
                while not self._stop.is_set():
                    now = time.monotonic()
                    while now >= next_send:
                        try:
                            cmd, delay, on_sent = self.out_q.get_nowait()
                        except queue.Empty:
                            break
                        self.sock.sendall((cmd + "\n").encode("ascii", "ignore"))
                        if on_sent:
                            on_sent()
                        if delay > 0:
                            next_send = now + delay
                            break
                    try:
                        data = self.sock.recv(65536)
                        if not data:
                            raise OSError("closed")
                        buf += data.decode("ascii", "ignore")
                        *lines, buf = buf.split("\n")
                        self.link._ingest(lines)
                        if len(buf) > 65536:
                            buf = ""
                    except socket.timeout:
                        pass
            except OSError:
                pass
            finally:
                try:
                    self.sock.close()
                except OSError:
                    pass
                self.link._set_connected(False)
            self._stop.wait(config.RECONNECT_MS / 1000)


class _Motor:
    """Мотор платы, которым управляют напрямую (M587): Z, E головки или ось стола."""

    def __init__(self, pos: float = 0.0):
        self.pos = pos
        self.target = pos
        self.speed = 5.0

    def move(self, dist: float):
        self.target = self.pos + dist

    def stop(self):
        self.target = self.pos

    def step(self, dt: float) -> bool:
        d = self.target - self.pos
        if abs(d) < 1e-9:
            return False
        s = self.speed * dt
        self.pos = self.target if abs(d) <= s else self.pos + math.copysign(s, d)
        return True


class _Simulator(QtCore.QObject):
    """Имитация связки «шлюз + две платы» в формате телеметрии (см. protocol.py).

    Модель: каретка XY; у каждой головки своя Z и свой поршень E; стол A/B;
    печатают головки из маски M650 — одинаковые Z и E, Z каждой со своей поправкой.
    Системы координат: MANUAL (ноль оператора), AUTO (поправки калибровки + подложка G54),
    CURRENT (от точки старта), INTERNAL (машинная).
    """

    JOG_DIRS = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
    SYS = ["MANUAL", "AUTO", "CURRENT", "INTERNAL"]           # номера M640
    LASER_XY = (-20.0, 10.0)                                  # где луч, машинные XY головки 1
    LASER_Z = 5.0                                             # высота луча, машинная Z
    PARK_Z = 50.0

    def __init__(self, link: "PrinterLink", comma: bool = False):
        super().__init__()
        self.link = link
        self.comma = comma
        n = config.N_HEADS
        self.xy = [0.0, 0.0]                        # машинные XY каретки
        self.v = [0.0, 0.0, 0.0]                    # скорость ручного перемещения (Z — маска)
        self.zs = [_Motor(self.PARK_Z) for _ in range(n)]
        self.es = [_Motor(0.0) for _ in range(n)]
        self.table = [_Motor(0.0), _Motor(0.0)]
        self.true_off = [round(random.uniform(-0.6, 0.6), 3) for _ in range(n)]   # «реальные» высоты сопел
        self.true_off[0] = 0.0
        self.offsets = [0.0] * n                    # поправки Z, известные шлюзу
        self.calibrated = 0
        self.table_dz = [0.0] * n                   # «луч → стол» (M656)
        self.table_mask = 0
        self.mask = config.mask_of([1, 2, 3])
        self.jog_speed = 10.0
        self.manual_zero = [0.0, 0.0, 0.0]
        self.plate = 0
        self.cur_sys, self.dest_sys = "CURRENT", "MANUAL"
        self.cur_off = [0.0, 0.0, 0.0]
        self.homing = [0.0, 0.0]                    # осталось базирования, с (плата 1, 2)
        self.temp = 23.0
        self.bed_sp = 0
        self.orig: list[str] = []
        self.queue: list = []
        self.wait_left = 0.0
        self.k_vel = 1.0
        self.line_num = [0, 0]
        self._tick = 0
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._step)
        self.timer.start(20)

    # --- геометрия ---
    def _lead(self) -> int:
        """Головка, по которой показываются координаты: первая из маски."""
        h = config.heads_of(self.mask)
        return (h[0] - 1) if h else 0

    def _machine(self) -> list[float]:
        return [self.xy[0], self.xy[1], self.zs[self._lead()].pos]

    def _offset(self, sys_name: str) -> list:
        if sys_name == "MANUAL":
            return list(self.manual_zero)
        if sys_name == "AUTO":
            return [0.0, 0.0, self.LASER_Z + self.offsets[self._lead()] + 1.0 + 2.0 * self.plate]
        if sys_name == "INTERNAL":
            return [0.0, 0.0, 0.0]
        return list(self.cur_off)

    def _set_cur(self, sys_name: str):
        self.cur_sys = sys_name
        self.cur_off = self._machine() if sys_name == "CURRENT" else self._offset(sys_name)

    def _set_z(self, z_machine_lead: float):
        """Z выбранных головок: одна и та же Z, каждой — со своей поправкой."""
        lead = self._lead()
        for i in config.heads_of(self.mask):
            k = i - 1
            self.zs[k].pos = self.zs[k].target = z_machine_lead + self.offsets[k] - self.offsets[lead]

    def _motor(self, dest: str, idx: int) -> _Motor | None:
        for k, h in enumerate(config.HEADS):
            if h["board"] == dest:
                if h["z"] == idx:
                    return self.zs[k]
                if h["e"] == idx:
                    return self.es[k]
        for k, a in enumerate(config.TABLE_AXES):
            if a["board"] == dest and a["motor"] == idx:
                return self.table[k]
        return None

    # --- команды ---
    def handle(self, cmd: str):
        parts = cmd.replace(",", ".").split()
        if len(parts) < 2 or parts[0] not in ("main", "num1", "num2"):
            return
        dest, c, args = parts[0], parts[1], parts[2:]
        if dest in ("num1", "num2"):
            self.line_num[0 if dest == "num1" else 1] += 1
            self._board(dest, c, args)
            return
        if c == "M611":
            if not self._busy():
                d = int(float(args[0])) if args else 0
                if 0 <= d < 6:
                    self._set_cur("CURRENT")
                    self.v = [k * self.jog_speed for k in self.JOG_DIRS[d]]
        elif c == "M610" and args:
            self.jog_speed = float(args[0])
        elif c == "M597":
            self.v = [0.0, 0.0, 0.0]
            if (args[0] if args else "0") == "0":
                self._load_program(self.orig)
            else:
                self.queue = []
        elif c == "M700":
            self._stop_all()
        elif c == "M598":
            self.orig = []
        elif c == "M596":
            self.orig.append(" ".join(args))
        elif c == "M615":
            self.queue = [("move_m", self._offset("MANUAL"), self.jog_speed)]
        elif c == "M612" and len(args) >= 7:
            v = [float(a) for a in args[:8]]
            m = self._machine()
            for i in range(3):
                if v[4 + i] == 1:
                    self.manual_zero[i] = m[i] - v[i]
            if self.cur_sys == "MANUAL":
                self.cur_off = self._offset("MANUAL")
        elif c == "M640" and args:
            n = int(float(args[0]))
            if 0 <= n < 4:
                self._set_cur(self.SYS[n])
        elif c == "M641" and args:
            self.dest_sys = "AUTO" if args[0] == "1" else "MANUAL"
            self._set_cur(self.dest_sys)
        elif c == "M637" and args:
            self.plate = int(float(args[0]))
        elif c == "M650" and args:
            self.queue = [("mask", int(float(args[0])))] + self.queue
        elif c == "M631":
            n = int(float(args[0])) if args else 0
            heads = [n] if n else config.heads_of(self.mask)
            acts = []
            for h in heads:
                acts += self._calib_actions(h)
            self.queue = acts + [("sys", self.dest_sys)] + self.queue
        elif c == "M656" and args:                  # «луч → стол» (демо: по текущей Z головки)
            n = int(float(args[0]))
            if 1 <= n <= config.N_HEADS:
                k = n - 1
                if len(args) >= 2 and args[1].upper() == "X":
                    self.table_mask &= ~(1 << k)
                else:
                    v = float(args[1]) if len(args) >= 2 else self.zs[k].pos - (self.LASER_Z + self.offsets[k])
                    self.table_dz[k] = round(v, 4)
                    self.table_mask |= 1 << k
                self._send_offsets()
        elif c == "M651" and len(args) >= 2:
            n = int(float(args[0]))
            if 1 <= n <= config.N_HEADS:
                self.offsets[n - 1] = float(args[1])
                self._send_offsets()
        elif c == "M652":
            self._send_offsets()
        elif c == "M653" and args:                  # стол: оба мотора в положение (демо: W = 0, A = 150 мм)
            a = args[0].upper()
            t = 0.0 if a == "W" else 150.0 if a == "A" else float(a)
            for m in self.table:
                m.speed = max(m.speed, 20.0)
                m.target = t
        elif c == "M654":
            for m in self.table:
                m.speed = max(m.speed, 20.0)
                m.target = 0.0
        elif c == "M618" and args:
            self.k_vel = max(float(args[0]), 1.0) / 100.0

    def _board(self, dest: str, c: str, args: list[str]):
        kv = {a[0]: a[1:] for a in args if a}
        b = 0 if dest == "num1" else 1
        if c == "M589":
            if "S" in kv:
                self._stop_board(b)
            elif "X" in kv:
                self.homing[b] = 2.0
                if b == 0:
                    self.queue = []
        elif c == "M587" and "I" in kv:
            m = self._motor(dest, int(float(kv["I"])))
            if m is None:
                return
            if "M" in kv:
                m.speed = max(float(kv["M"]), 0.001)
            if "H" in kv:
                m.speed = max(m.speed, 10.0)
                m.target = 0.0 if m not in self.zs else self.PARK_Z
            if "S" in kv:
                d = float(kv["S"])
                if d == 0:
                    m.stop()
                else:
                    m.move(d)
            if "P" in kv:
                m.target = float(kv["P"])
        elif c == "M140" and "S" in kv:
            self.bed_sp = int(float(kv["S"]))

    def _stop_board(self, b: int):
        self.homing[b] = 0.0
        for k, h in enumerate(config.HEADS):
            if h["board"] == ("num1", "num2")[b]:
                self.zs[k].stop()
                self.es[k].stop()
        for a, m in zip(config.TABLE_AXES, self.table):
            if a["board"] == ("num1", "num2")[b]:
                m.stop()
        if b == 0:
            self.v = [0.0, 0.0, 0.0]
            self.queue = []
            self.wait_left = 0.0

    def _stop_all(self):
        self._stop_board(0)

    def _send_offsets(self):
        vals = " ".join(f"{o:.4f}" for o in self.offsets)
        tab = " ".join(f"{t:.4f}" for t in self.table_dz)
        self.link._ingest([f"off {vals} {self.calibrated} {tab} {self.table_mask}"])

    def _calib_actions(self, n: int) -> list:
        """Калибровка головки n: все Z вверх, сопло n к лучу, опускание до перекрытия луча."""
        k = n - 1
        px, py = config.HEADS[k]["pitch"]
        return [("sys", "INTERNAL"), ("park",),
                ("move_xy", (self.LASER_XY[0] - px, self.LASER_XY[1] - py), 20.0),
                ("z_one", k, self.LASER_Z + 3.0, 10.0),
                ("probe", k), ("z_one", k, self.PARK_Z, 10.0)]

    def _load_program(self, lines: list[str]):
        """Программа → действия: движения (X Y Z E), паузы, M650 / T, G54, нагрев. A/B — пропускаются."""
        acts = []
        p = [0.0, 0.0, 0.0]
        tab = [self.table[0].pos, self.table[1].pos]
        vel = 10.0
        rel = False
        first = True
        for line in lines:
            vals = line.upper().split()
            if not vals:
                continue
            h = vals[0]
            words = {}
            for tok in vals[1:]:
                try:
                    words[tok[0]] = float(tok[1:])
                except (ValueError, IndexError):
                    pass
            if h in ("G0", "G1", "G00", "G01"):
                if rel:
                    p = [p[0] + words.get("X", 0), p[1] + words.get("Y", 0), p[2] + words.get("Z", 0)]
                else:
                    p = [words.get("X", p[0]), words.get("Y", p[1]), words.get("Z", p[2])]
                # слова A/B (стол) шлюз пропускает — стол в программе не двигается
                if "F" in words:
                    vel = words["F"] / 60.0
                if first:
                    acts.append(("start_chunk",))
                    first = False
                acts.append(("move", list(p), vel, list(tab)))
            elif h == "G90":
                rel = False
            elif h == "G91":
                rel = True
            elif h == "G4":
                acts.append(("wait", words.get("S", 0.0) + words.get("P", 0.0) / 1000.0))
            elif h == "G54":
                acts.append(("plate", int(words.get("X", 0))))
                first = True
            elif h == "M650":
                acts.append(("mask", int(words.get("S", 0))))
                first = True
            elif h.startswith("T"):
                try:
                    acts.append(("mask", 1 << (int(h[1:]) - 1)))
                except ValueError:
                    pass
                first = True
            elif h in ("M140", "M190"):
                acts.append(("bed", int(words.get("S", 0))))
        self.queue = acts

    def _busy(self) -> bool:
        return bool(any(self.homing) or self.queue or any(self.v))

    def _step(self):
        dt = 0.02
        for b in (0, 1):
            if self.homing[b] > 0:
                self.homing[b] -= dt
                if self.homing[b] <= 0:
                    self.homing[b] = 0.0
                    for k, h in enumerate(config.HEADS):
                        if h["board"] == ("num1", "num2")[b]:
                            self.zs[k].pos = self.zs[k].target = self.PARK_Z
                    if b == 0:
                        self.xy = [0.0, 0.0]
                    else:
                        for m in self.table:
                            m.pos = m.target = 0.0
        self.xy = [self.xy[i] + self.v[i] * dt for i in range(2)]
        if self.v[2]:
            self._set_z(self.zs[self._lead()].pos + self.v[2] * dt)
        moving = [False, False]
        for k, h in enumerate(config.HEADS):
            b = 0 if h["board"] == "num1" else 1
            moving[b] |= self.zs[k].step(dt)
            moving[b] |= self.es[k].step(dt)
        for a, m in zip(config.TABLE_AXES, self.table):
            moving[0 if a["board"] == "num1" else 1] |= m.step(dt)
        running = waiting = 0
        while self.queue:
            a = self.queue[0]
            kind = a[0]
            if kind == "start_chunk":
                self.cur_off = self._machine() if self.cur_sys == "CURRENT" else self._offset(self.cur_sys)
                self.queue.pop(0)
                continue
            if kind == "sys":
                self._set_cur(a[1]); self.queue.pop(0); continue
            if kind == "plate":
                self.plate = a[1]; self.queue.pop(0); continue
            if kind == "bed":
                self.bed_sp = a[1]; self.queue.pop(0); continue
            if kind == "mask":
                z = self.zs[self._lead()].pos
                self.mask = a[1] & ((1 << config.N_HEADS) - 1)
                for k in range(config.N_HEADS):           # невыбранные — в парковку
                    if not self.mask >> k & 1:
                        self.zs[k].pos = self.zs[k].target = self.PARK_Z
                self._set_z(z)
                self.queue.pop(0)
                continue
            if kind == "park":
                for m in self.zs:
                    m.pos = m.target = self.PARK_Z
                self.queue.pop(0)
                continue
            if kind == "probe":
                k = a[1]
                m = self.zs[k]
                hit = self.LASER_Z + self.true_off[k]
                m.speed = 1.0
                running = 1
                if m.pos - hit > 1.0 * dt:
                    m.pos -= 1.0 * dt
                    m.target = m.pos
                    break
                self.offsets[k] = round(m.pos - self.LASER_Z, 4)
                self.calibrated |= 1 << k
                self._send_offsets()
                self.queue.pop(0)
                continue
            if kind == "wait":
                if self.wait_left <= 0:
                    self.wait_left = a[1]
                self.wait_left -= dt
                waiting = 1
                if self.wait_left <= 0:
                    self.queue.pop(0)
                break
            if kind == "z_one":
                m = self.zs[a[1]]
                m.target, m.speed = a[2], a[3]
                if m.step(dt):
                    running = 1
                    break
                self.queue.pop(0)
                continue
            if kind in ("move", "move_m", "move_xy"):
                if kind == "move_xy":
                    tgt = [a[1][0], a[1][1], self.zs[self._lead()].pos]
                else:
                    off = [0.0, 0.0, 0.0] if kind == "move_m" else self.cur_off
                    tgt = [a[1][i] + off[i] for i in range(3)]
                cur = self._machine()
                d = [tgt[i] - cur[i] for i in range(3)]
                dist = math.sqrt(sum(c * c for c in d))
                step = min(a[2] * self.k_vel, 40.0) * dt
                running = 1
                if kind == "move" and len(a) > 3:
                    for m, t in zip(self.table, a[3]):
                        m.target, m.speed = t, 30.0
                        m.step(dt)
                    if dist <= 1e-9 and any(abs(m.target - m.pos) > 1e-6 for m in self.table):
                        break
                if dist <= step:
                    self.xy = tgt[:2]
                    self._set_z(tgt[2])
                    self.queue.pop(0)
                else:
                    self.xy = [cur[i] + d[i] / dist * step for i in range(2)]
                    self._set_z(cur[2] + d[2] / dist * step)
                break
            self.queue.pop(0)
        target = self.bed_sp if self.bed_sp > 0 else 23.0
        self.temp += (target - self.temp) * 0.004
        self._emit(running, waiting, moving)

    def _emit(self, running: int, waiting: int, moving: list):
        self._tick += 1
        send = self._tick % 3
        busy1 = int(bool(self._busy() and not waiting) or self.homing[0] > 0 or moving[0])
        flags1 = f"{busy1}{int(running or any(self.v))}{running}{waiting}0"
        flags2 = f"{int(self.homing[1] > 0 or moving[1])}0000"
        m = self._machine()
        cur = [m[i] - self.cur_off[i] for i in range(3)]
        dest = self._offset(self.dest_sys)
        tool = [m[i] - dest[i] for i in range(3)]
        mask = "".join("1" if self.mask >> i & 1 else "0" for i in range(config.N_HEADS))
        z1 = [self.zs[k].pos for k in range(3)]
        e1 = [self.es[k].pos for k in range(3)]
        tail1 = [mask] + cur + m + tool + [self.cur_sys] + z1 + e1
        tail2 = [self.table[0].pos, self.table[1].pos] + [self.zs[k].pos for k in range(3, 6)] + \
                [self.es[k].pos for k in range(3, 6)]
        laser = "0"                                 # уровень входа лазера: «1» — перекрыт (laser_blocked_level 1)
        for k in range(config.N_HEADS):
            px, py = config.HEADS[k]["pitch"]
            if (abs(self.xy[0] + px - self.LASER_XY[0]) < 1 and abs(self.xy[1] + py - self.LASER_XY[1]) < 1
                    and self.zs[k].pos <= self.LASER_Z + self.true_off[k] + 1e-6):
                laser = "1"
        stage1 = 1 if self.homing[0] > 0 else 0
        stage2 = 1 if self.homing[1] > 0 else 0
        t100 = int(self.temp * 100)
        if send == 0:
            v1 = [0, laser + laser, "00000000", 0, self._tick, "000", "00000000", "00000000", f"23{stage1}"]
            v2 = [0, "11", "00000000", 0, self._tick, "000", "00000000", "00000000", f"23{stage2}"]
        elif send == 1:
            v1 = [int(self.xy[0] * 80), int(self.xy[1] * 80)] + [int(z * 400) for z in z1] + [0] * 3
            v2 = [0] * 8
        else:
            bed = [t100, 0, self.bed_sp * 100]          # стол — на плате BED_BOARD
            idle = [2300, 0, 0]
            v1, v2 = (bed, idle) if config.BED_BOARD == 1 else (idle, bed)
        lines = [format_state_line(1, send, v1, self.line_num[0], 0, flags1, tail1, self.comma),
                 format_state_line(2, send, v2, self.line_num[1], 0, flags2, tail2, self.comma)]
        self.link._ingest(lines)


class PrinterLink(QtCore.QObject):
    """Единая точка общения интерфейса с принтером."""

    connected_changed = QtCore.pyqtSignal(bool)
    state_changed = QtCore.pyqtSignal(int, object)       # номер платы, BoardState (≤40 Гц)
    offsets_changed = QtCore.pyqtSignal(list, int)       # поправки Z головок, маска откалиброванных
    raw_lines = QtCore.pyqtSignal(list)
    command_sent = QtCore.pyqtSignal(str)
    upload_progress = QtCore.pyqtSignal(int, int)
    blocked = QtCore.pyqtSignal(str)
    homed_changed = QtCore.pyqtSignal(bool)
    zero_changed = QtCore.pyqtSignal()

    def __init__(self, settings: config.UserSettings):
        super().__init__()
        self.settings = settings
        self.states: dict[int, BoardState] = {1: BoardState(board=1), 2: BoardState(board=2)}
        self.offsets: list = [None] * config.N_HEADS     # None — шлюз ещё не прислал
        self.calibrated = 0
        self.table_dz: list | None = None                # «луч → стол» головок, мм (None — шлюз не прислал)
        self.table_mask = 0                              # у каких головок оно измерено
        self.connected = False
        self.homed = False
        self._lock = threading.Lock()
        self._dirty: set[int] = set()
        self._raw = collections.deque(maxlen=300)
        self._conn_pending: bool | None = None
        self._upload = [0, 0]
        self._upload_dirty = False
        self._homed_event = False
        self._offsets_pending = None
        self.last_rx: dict[int, float] = {}
        self._home_wait = 0.0
        self._home_seen_move = False
        # скорость Home: после окончания базирования платы — вернуть моторам Z их V (v_def)
        self._vrestore: dict[int, list[str]] = {}       # плата → команды возврата
        self._vwait: dict[int, list] = {}               # плата → [время старта, моторы поехали]
        self._vrestore_due: list[str] = []
        self._worker: _TcpWorker | None = None
        self._sim: _Simulator | None = None
        self.motion_lock = lambda: False
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._pump)
        self._timer.start(UI_PERIOD_MS)

    # --- жизненный цикл ---
    def start(self):
        self.stop()
        if self.settings.demo:
            self._sim = _Simulator(self)
            self._set_connected(True)
        else:
            self._worker = _TcpWorker(self, self.settings.host, int(self.settings.port))
            self._worker.start()

    def stop(self):
        if self._worker:
            self._worker.stop()
            self._worker = None
        if self._sim:
            self._sim.timer.stop()
            self._sim.deleteLater()
            self._sim = None
        self._set_connected(False)
        self._pump()

    def drain(self, timeout: float = 1.0):
        w = self._worker
        if not w or not self.connected:
            return
        end = time.monotonic() + timeout
        while not w.out_q.empty() and time.monotonic() < end:
            time.sleep(0.01)
        time.sleep(0.05)

    @property
    def is_demo(self) -> bool:
        return self._sim is not None

    # --- отправка ---
    def send(self, cmd: str, log: bool = True, delay: float = 0.0, on_sent=None) -> bool:
        """Отправить команду. False — не отправлена: идёт печать, а команда её прервала бы."""
        if self.motion_lock() and any(motion_command(c) for c in cmd.split("\n")):
            self.blocked.emit(cmd)
            return False
        self._track(cmd)
        if log:
            self.command_sent.emit(cmd)
        if self._sim:
            for c in cmd.split("\n"):
                self._sim.handle(c)
            if on_sent:
                on_sent()
        elif self._worker:
            self._worker.out_q.put((cmd, delay, on_sent))
        return True

    def send_many(self, cmds, log: bool = True) -> bool:
        for c in cmds:
            if not self.send(c, log):
                return False
        return True

    def _track(self, cmd: str):
        c = " ".join(cmd.split())
        if c.startswith("main M612"):
            self.zero_changed.emit()
        if c.startswith("num1 M589 X"):
            with self._lock:
                self._home_wait = time.monotonic()
                self._home_seen_move = False
            self._set_homed(False)
        elif c in ("main M700", "num1 M589 S"):
            with self._lock:
                self._home_wait = 0.0
                for b in list(self._vrestore):               # стоп — вернуть скорость сразу
                    self._vrestore_due += self._vrestore.pop(b)
                self._vwait.clear()

    def home_speed_restore(self, restore: dict[int, list[str]]):
        """Перед Home: какие команды отправить каждой плате, когда её базирование закончится."""
        with self._lock:
            self._vrestore.clear()                        # новый Home заменяет прежний
            self._vwait.clear()
            for b, cmds in restore.items():
                if cmds:
                    self._vrestore[b] = list(cmds)
                    self._vwait[b] = [time.monotonic(), False]

    def send_saved_settings(self):
        """После подключения — то, что шлюз не хранит: скорость, коэффициенты, СК, головки."""
        s = self.settings
        self.send_many([Cmd.jog_speed(s.jog_speed), Cmd.speed_factor(s.speed_pct),
                        Cmd.extrusion_factor(s.flow_pct), Cmd.autocalibration(s.autocalibration),
                        Cmd.print_mask(s.print_mask), Cmd.REQUEST_OFFSETS])

    def flush(self):
        if self._worker:
            self._worker.flush()
        with self._lock:
            self._upload = [0, 0]
            self._upload_dirty = True

    def upload_program(self, lines: list[str]) -> int:
        """Залить программу в шлюз (main M596 …) и запустить (main M597 0)."""
        clean = [ln.split(";")[0].strip() for ln in lines]
        clean = [ln for ln in clean if ln]
        total = len(clean)
        with self._lock:
            self._upload = [0, total]
            self._upload_dirty = True

        def sent(k):
            def f():
                with self._lock:
                    self._upload[0] += k
                    self._upload_dirty = True
            return f

        self.send_many(Cmd.PROGRAM_PREPARE)
        for i in range(0, total, UPLOAD_BATCH):
            chunk = clean[i:i + UPLOAD_BATCH]
            body = "\n".join(Cmd.program_line(ln) for ln in chunk)
            self.send(body, log=False, delay=UPLOAD_DELAY_S, on_sent=sent(len(chunk)))
        self.command_sent.emit(f"… {total} строк программы (main M596 …)")
        self.send(Cmd.PROGRAM_START)
        return total

    # --- приём (фоновый поток или симулятор) ---
    def _ingest(self, lines):
        with self._lock:
            for ln in lines:
                ln = ln.strip()
                if not ln:
                    continue
                self._raw.append(ln)
                if ln.startswith("off "):
                    r = parse_offsets_line(ln)
                    if r:
                        self._offsets_pending = r
                    continue
                idx = ln.find("st")
                if idx < 0:
                    continue
                try:
                    board = int(ln[idx + 2: idx + 3])
                except ValueError:
                    continue
                st = parse_state_line(ln, self.states.get(board))
                if not st:
                    continue
                if board in self._vwait:
                    w = self._vwait[board]
                    if st.moving or st.home_stage:
                        w[1] = True
                    elif w[1] or time.monotonic() - w[0] > HOME_TIMEOUT_S:
                        del self._vwait[board]
                        self._vrestore_due += self._vrestore.pop(board, [])
                if board == 1 and self._home_wait:
                    # Home выполнен, когда моторы после команды поехали и остановились
                    if st.moving or st.home_stage:
                        self._home_seen_move = True
                    elif self._home_seen_move:
                        self._home_wait = 0.0
                        self._homed_event = True
                    elif time.monotonic() - self._home_wait > HOME_TIMEOUT_S:
                        self._home_wait = 0.0
                self.states[board] = st
                self.last_rx[board] = time.monotonic()
                self._dirty.add(board)

    def _set_connected(self, ok: bool):
        with self._lock:
            self._conn_pending = ok

    def _pump(self):
        with self._lock:
            conn = self._conn_pending
            self._conn_pending = None
            dirty = sorted(self._dirty)
            self._dirty.clear()
            states = {b: self.states[b] for b in dirty}
            raw = list(self._raw)
            self._raw.clear()
            homed_event = self._homed_event
            self._homed_event = False
            vrestore, self._vrestore_due = self._vrestore_due, []
            up = list(self._upload) if self._upload_dirty else None
            self._upload_dirty = False
            offs = self._offsets_pending
            self._offsets_pending = None
        if conn is not None and conn != self.connected:
            self.connected = conn
            if not conn:
                self._set_homed(False)
            else:
                self.send_saved_settings()
            self.connected_changed.emit(conn)
        if homed_event:
            self._set_homed(True)
        if vrestore:
            self.send_many(vrestore, log=False)
        if offs is not None:
            self.offsets, self.calibrated = list(offs[0]), offs[1]
            self.table_dz = list(offs[2]) if offs[2] is not None else None
            self.table_mask = offs[3]
            self.offsets_changed.emit(self.offsets, self.calibrated)
        for b, st in states.items():
            self.state_changed.emit(b, st)
        if raw:
            self.raw_lines.emit(raw)
        if up is not None:
            self.upload_progress.emit(*up)

    def _set_homed(self, v: bool):
        if v != self.homed:
            self.homed = v
            self.homed_changed.emit(v)

    # --- координаты и головки ---
    def reset_zero(self):
        st = self.states[1]
        self.send(Cmd.set_position(st.mx, st.my, st.mz))

    def prog_xyz(self, st: BoardState | None = None) -> tuple[float, float, float]:
        st = st or self.states[1]
        return st.x, st.y, st.z

    def machine_xyz(self, st: BoardState | None = None) -> tuple[float, float, float]:
        st = st or self.states[1]
        return st.mx, st.my, st.mz

    def tool_xyz(self, st: BoardState | None = None) -> tuple[float, float, float]:
        st = st or self.states[1]
        return st.tx, st.ty, st.tz

    def head_z(self, n: int) -> float | None:
        """Машинная Z головки n (1..6) по телеметрии шлюза."""
        b = 1 if n <= 3 else 2
        v = self.states[b].heads_z
        return v[(n - 1) % 3] if len(v) == 3 else None

    def head_e(self, n: int) -> float | None:
        b = 1 if n <= 3 else 2
        v = self.states[b].heads_e
        return v[(n - 1) % 3] if len(v) == 3 else None

    def table_angles(self) -> list:
        return list(self.states[2].table)

    def active_mask(self) -> int:
        """Головки, которые печатают, по данным шлюза; пока не сообщил — из настроек."""
        m = self.states[1].mask
        return m if m >= 0 else self.settings.print_mask

    @property
    def main(self) -> BoardState:
        return self.states[1]

    def bed_temp(self) -> float:
        return self.states[config.BED_BOARD].bed_temp

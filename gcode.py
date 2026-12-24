"""G-код: отправка в шлюз и модель исполнения для превью, прогресса и оценки времени.

Отправка — без изменений: уходят исходные строки, из которых убраны только комментарии
(«; …» и «( … )») и пустые строки. Разбирает программу шлюз (PathPlanner.cs,
convert_g_code_to_stepperframes — стандартный G-код, как в шлюзе Fabion).

Что понимает шлюз:
- G0 / G1 X Y Z E F — движение; слова A B (стол) шлюз пропускает — стол только с пульта;
- G2 / G3 (I J или R) — дуги; G4 P<мс> / S<с> — пауза; G28 — базирование;
- G90 / G91, M82 / M83, G92 — абсолютные/относительные координаты и E;
- M140 / M190 S<°C> — термостол (M190 ждёт нагрева); M106 / M107 — выходы;
- M650 S<маска> — какие головки печатают (НОВОЕ); T<n> — печатает только головка n;
- G54 X<i> — подложка i (сдвиг из settings_printer.json шлюза).
Регистр не важен, номера строк N… и контрольные суммы * шлюз отбрасывает.

Z и E в программе — общие для всех выбранных головок: шлюз раздаёт их всем головкам из
маски, Z каждой — со своей поправкой из калибровки лазером. Превью показывает траекторию
ведущей головки (первой из маски), копии остальных — со сдвигом по шагу головок на каретке.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

from . import config


# ─────────────────────────── отправка ───────────────────────────
def strip_comment(raw: str) -> str:
    line = raw.split(";", 1)[0]
    if "(" in line:
        line = re.sub(r"\([^)]*\)", "", line)
    return line.strip()


def clean_lines(text: str) -> list[tuple[int, str]]:
    """[(номер строки файла с 1, строка без комментария)] — то, что уходит в шлюз."""
    out = []
    for n, raw in enumerate(text.splitlines(), start=1):
        s = strip_comment(raw)
        if s:
            out.append((n, s))
    return out


_WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))?")


def words(line: str) -> list[tuple[str, float | None]]:
    """Слова строки, как parse_gcode_words в шлюзе: буква + число, пробелы не обязательны."""
    s = line.split("*", 1)[0]
    out = []
    for m in _WORD.finditer(s):
        num = m.group(2)
        out.append((m.group(1).upper(), float(num) if num is not None else None))
    return [w for w in out if w[0] != "N"]


@dataclass
class Report:
    """Что из программы выполнит шлюз — для экрана «Печать»."""
    src_count: int = 0
    sent: int = 0
    moves: int = 0
    passed: Counter = field(default_factory=Counter)
    dropped: Counter = field(default_factory=Counter)
    notes: list = field(default_factory=list)
    tools: list = field(default_factory=list)            # T по порядку
    masks: list = field(default_factory=list)            # маски M650 / T по порядку
    plates: list = field(default_factory=list)           # G54 X по порядку
    table_moves: int = 0                                 # строк с A / B (шлюз их пропускает)

    def note(self, text: str):
        if text not in self.notes:
            self.notes.append(text)

    def summary(self) -> str:
        s = f"{self.src_count} строк уходит в шлюз без изменений; движений {self.moves}"
        if self.table_moves:
            s += f" (слова A/B стола в {self.table_moves} строках шлюз пропустит — стол только с пульта)"
        if self.passed:
            s += "; команды: " + ", ".join(f"{k}×{v}" for k, v in self.passed.most_common())
        if self.dropped:
            items = ", ".join(f"{k}×{v}" for k, v in self.dropped.most_common(6))
            more = "" if len(self.dropped) <= 6 else " …"
            s += f"; шлюз пропустит: {items}{more}"
        return s


@dataclass
class Segment:
    x0: float
    y0: float
    z0: float
    x1: float
    y1: float
    z1: float
    extrude: bool
    tool: int             # ведущая головка (индекс 0..5) — цвет в превью
    line_no: int          # индекс строки в exec_lines
    t0: float = 0.0
    dt: float = 0.0
    mask: int = 0         # какие головки печатают этот отрезок


@dataclass
class Program:
    text: str = ""
    conversion: Report | None = None
    exec_lines: list = field(default_factory=list)
    src_lines: list = field(default_factory=list)
    segments: list = field(default_factory=list)
    layers: list = field(default_factory=list)
    bounds: tuple = (0.0, 0.0, 0.0, 0.0)
    zmax: float = 0.0
    extrude_len: float = 0.0
    travel_len: float = 0.0
    est_seconds: float = 0.0
    tools: set = field(default_factory=set)              # ведущие головки печатающих отрезков
    used_mask: int = 0                                   # все головки, которые что-то печатают
    sets_mask: bool = False                              # программа сама выбирает головки (M650 / T)
    has_m190: bool = False
    first_tool: int | None = None                        # для совместимости
    first_tool_line: int = -1
    tool_changes: list = field(default_factory=list)

    def layer_index(self, z: float) -> int:
        if not self.layers:
            return 0
        return min(range(len(self.layers)), key=lambda i: abs(self.layers[i] - z))

    def segment_layer(self, seg: Segment) -> int:
        return self.layer_index(seg.z1)

    def remaining_at(self, seg_index: int, t: float) -> float:
        if not self.segments:
            return 0.0
        i = max(0, min(seg_index, len(self.segments) - 1))
        s = self.segments[i]
        return max(0.0, self.est_seconds - (s.t0 + s.dt * max(0.0, min(1.0, t))))


def _lead(mask: int) -> int:
    h = config.heads_of(mask)
    return h[0] - 1 if h else 0


def _arc_points(p0, p1, w: dict, cw: bool, seg: float = 0.5) -> list:
    """Точки дуги G2/G3 в плоскости XY (I J от начала или R)."""
    x0, y0 = p0[0], p0[1]
    x1, y1 = p1[0], p1[1]
    if w.get("R") is not None and w.get("I") is None and w.get("J") is None:
        r = w["R"]
        d = math.hypot(x1 - x0, y1 - y0)
        if d < 1e-9 or abs(r) < d / 2:
            return [p1]
        h = math.sqrt(max(r * r - d * d / 4, 0.0))
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        ux, uy = (x1 - x0) / d, (y1 - y0) / d
        sgn = (1 if cw else -1) * (1 if r > 0 else -1)
        cx, cy = mx + sgn * h * uy, my - sgn * h * ux
    else:
        cx, cy = x0 + (w.get("I") or 0.0), y0 + (w.get("J") or 0.0)
    r = math.hypot(x0 - cx, y0 - cy)
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    da = a1 - a0
    if cw and da >= 0:
        da -= 2 * math.pi
    if not cw and da <= 0:
        da += 2 * math.pi
    n = max(2, int(abs(da) * max(r, 1e-6) / seg))
    pts = []
    for k in range(1, n + 1):
        a = a0 + da * k / n
        f = k / n
        pts.append([cx + r * math.cos(a), cy + r * math.sin(a), p0[2] + (p1[2] - p0[2]) * f])
    return pts


def parse(text: str, mask: int | None = None) -> Program:
    """Разобрать программу так, как её выполнит шлюз. mask — головки, выбранные перед стартом."""
    rep = Report()
    p = Program(text=text, conversion=rep)
    lines = clean_lines(text)
    p.exec_lines = [s for _, s in lines]
    p.src_lines = [n for n, _ in lines]
    rep.src_count = rep.sent = len(lines)

    cur_mask = config.mask_of([1]) if mask is None else (mask or config.mask_of([1]))
    pos_rel = extr_rel = False
    lp = [0.0, 0.0, 0.0]            # логические координаты программы
    off = [0.0, 0.0, 0.0]           # смещение G92
    e_log, e_off = 0.0, 0.0
    vel = 10.0
    pos = None                      # где сопло (координаты программы); None — неизвестно
    e_prev = 0.0
    chunk_start = True
    t = 0.0
    zs = set()
    minx = miny = math.inf
    maxx = maxy = -math.inf
    table = [0.0, 0.0]

    def add_segment(a, b, extrude, idx, dt):
        nonlocal t, minx, maxx, miny, maxy
        p.segments.append(Segment(a[0], a[1], a[2], b[0], b[1], b[2], extrude, _lead(cur_mask), idx, t, dt, cur_mask))
        t += dt
        d = math.dist(a, b)
        if extrude:
            p.extrude_len += d
            zs.add(round(b[2], 3))
            p.tools.add(_lead(cur_mask))
            p.used_mask |= cur_mask
        else:
            p.travel_len += d
        for px, py in ((a[0], a[1]), (b[0], b[1])):
            minx, maxx = min(minx, px), max(maxx, px)
            miny, maxy = min(miny, py), max(maxy, py)
        p.zmax = max(p.zmax, a[2], b[2])

    for idx, line in enumerate(p.exec_lines):
        ws = words(line)
        if not ws:
            continue
        letter, code = ws[0]
        args = {k: v for k, v in ws[1:]}
        icode = int(code) if code is not None and float(code).is_integer() else code
        known = True

        if letter == "G" and icode in (0, 1, 2, 3):
            rep.moves += 1
            new = list(lp)
            for i, ax in enumerate("XYZ"):
                if args.get(ax) is not None:
                    new[i] = (lp[i] + args[ax]) if pos_rel else args[ax]
            if args.get("E") is not None:
                e_log = (e_log + args["E"]) if (extr_rel or pos_rel) else args["E"]
            if args.get("F") is not None:
                vel = max(args["F"] / 60.0, 0.01)
            rot = [args.get("A"), args.get("B")]
            rot_dt = 0.0
            if any(r is not None for r in rot):
                rep.table_moves += 1
                for k in (0, 1):
                    if rot[k] is not None:
                        nv = table[k] + rot[k] if pos_rel else rot[k]
                        rot_dt = 0.0                     # шлюз стол в программе не двигает
                        table[k] = nv
            lp = new
            p_abs = [lp[i] + off[i] for i in range(3)]
            e_abs = e_log + e_off
            if pos is not None:
                # вертикальный ход с E (выборка хода поршня на спуске) — не нить: в длину и на 3D не идёт
                moved_xy = icode in (2, 3) or abs(p_abs[0] - pos[0]) > 1e-9 or abs(p_abs[1] - pos[1]) > 1e-9
                extrude = e_abs - e_prev > 1e-9 and moved_xy
                pts = [p_abs] if icode in (0, 1) else _arc_points(pos, p_abs, args, icode == 2)
                total = sum(math.dist(a, b) for a, b in zip([pos] + pts[:-1], pts)) or 0.0
                a = pos
                for b in pts:
                    d = math.dist(a, b)
                    if d > 1e-9:
                        add_segment(a, b, extrude, idx, d / vel)
                    a = b
                if total <= 1e-9 and abs(e_abs - e_prev) > 1e-9:
                    t += abs(e_abs - e_prev) / max(vel, 0.01)       # только E: подкачка/втягивание
                t += rot_dt if total <= 1e-9 else 0.0
            elif rot_dt:
                t += rot_dt
            pos = list(p_abs)
            chunk_start = False
            e_prev = e_abs
        elif letter == "G" and icode == 4:
            s = (args.get("S") or 0.0) + (args.get("P") or 0.0) / 1000.0
            t += s
            rep.passed["G4"] += 1
        elif letter == "G" and icode == 28:
            rep.passed["G28"] += 1
            t += config.HOME_EST_S
            pos = None
        elif letter == "G" and icode == 90:
            pos_rel = False
        elif letter == "G" and icode == 91:
            pos_rel = True
        elif letter == "M" and icode == 82:
            extr_rel = False
        elif letter == "M" and icode == 83:
            extr_rel = True
        elif letter == "G" and icode == 92:
            if len(ws) == 1:
                args = {"X": 0.0, "Y": 0.0, "Z": 0.0, "E": 0.0}
            for i, ax in enumerate("XYZ"):
                if args.get(ax) is not None:
                    off[i] = lp[i] + off[i] - args[ax]
                    lp[i] = args[ax]
            if args.get("E") is not None:
                e_off = e_log + e_off - args["E"]
                e_log = args["E"]
        elif letter == "G" and icode == 54:
            rep.plates.append(int(args.get("X") or 0))
            rep.passed["G54"] += 1
            chunk_start = True
        elif letter == "M" and icode in (106, 107):
            rep.passed[f"M{icode}"] += 1
        elif letter == "M" and icode in (140, 190):
            rep.passed[f"M{icode}"] += 1
            if icode == 190:
                p.has_m190 = True
                rep.note("M190 ждёт нагрева стола — время ожидания в оценку не входит")
        elif letter == "M" and icode in (104, 109):
            rep.passed[f"M{icode}"] += 1
            rep.note("M104/M109 (температура шприца): блока термоконтроля на этом принтере нет")
        elif letter == "M" and icode == 650:
            m = int(args.get("S") or 0) & ((1 << config.N_HEADS) - 1)
            rep.masks.append(m)
            rep.passed["M650"] += 1
            p.sets_mask = True
            if not m:
                rep.note("M650 S0 — ни одна головка не выбрана: отрезки пройдут без печати")
            cur_mask = m or cur_mask
            t += config.TOOL_CHANGE_EST_S
            chunk_start = True
        elif letter == "T":
            n = int(code or 0)
            rep.tools.append(n)
            rep.passed["T"] += 1
            p.tool_changes.append((idx, n))
            p.sets_mask = True
            if 1 <= n <= config.N_HEADS:
                cur_mask = 1 << (n - 1)
                rep.masks.append(cur_mask)
            else:
                rep.note(f"T{n}: головки нумеруются с 1 до {config.N_HEADS}")
            t += config.TOOL_CHANGE_EST_S
            chunk_start = True
        else:
            known = False

        if not known:
            rep.dropped[f"{letter}{icode if code is not None else ''}"] += 1

    p.est_seconds = t
    if not zs:
        zs = {round(s.z1, 3) for s in p.segments}
    p.layers = sorted(zs)
    if minx is not math.inf:
        p.bounds = (minx, miny, maxx, maxy)
    return p


def fmt_duration(sec: float) -> str:
    sec = int(round(max(0.0, sec)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h} ч {m:02d} мин" if h else f"{m} мин {s:02d} с"

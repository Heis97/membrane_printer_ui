"""Главная: задание, готовность принтера, головки, термостол, стол, координаты."""
from __future__ import annotations

import time

from PyQt5 import QtCore, QtWidgets
from PyQt5.QtCore import Qt

from .. import config, gcode
from ..context import Ctx
from ..job import Job
from ..protocol import COORD_SYSTEMS_SHORT, Cmd, coord_system_name, coord_system_short
from ..widgets import Card, ElidedLabel, Led, Pill, Tile, ValueLabel, button, label
from .components import BedCard, HeadCard, HeadChips, home_commands, page_layout, start_with_checks


class HomePage(QtWidgets.QWidget):
    title = "Главная"

    def __init__(self, ctx: Ctx):
        super().__init__()
        self.ctx = ctx
        _, lay = page_layout(self)

        # ── ряд 1: задание + готовность ──
        row1 = QtWidgets.QHBoxLayout()
        row1.setSpacing(20)

        job = Card("Текущее задание")
        self.job_pill = Pill("Готов", "idle", reserve=Job.TITLES.values())
        job.add_to_header(self.job_pill)
        self.job_name = ElidedLabel("Программа не загружена", "MidValue")
        job.add(self.job_name)
        self.job_info = ElidedLabel("Откройте файл G-кода на экране «Печать»", "Muted")
        job.add(self.job_info)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setFormat("%p%")
        job.add(self.bar)
        tiles = QtWidgets.QHBoxLayout()
        dur = ("00 ч 00 мин", "00 мин 00 с")
        self.t_elapsed = Tile("Прошло", "—", reserve=dur)
        self.t_left = Tile("Осталось (оценка)", "—", reserve=dur)
        self.t_layers = Tile("Слоёв", "—", reserve="00000")
        for t in (self.t_elapsed, self.t_left, self.t_layers):
            tiles.addWidget(t)
        tiles.addStretch(1)
        job.add(tiles)
        btns = QtWidgets.QHBoxLayout()
        self.b_start = button("▶  Старт", "go", lambda: start_with_checks(self, ctx))
        self.b_start.setMinimumWidth(200)
        btns.addWidget(self.b_start)
        btns.addWidget(button("Экран печати", None, lambda: ctx.navigate("print")))
        self.b_stop = button("Остановить", "danger", ctx.job.stop)
        btns.addWidget(self.b_stop)
        btns.addStretch(1)
        job.add(btns)
        row1.addWidget(job, 3)

        ready = Card("Готовность принтера")
        self.led_b1 = Led("Плата 1: X, Y, головки 4–6")
        self.led_b2 = Led("Плата 2: стол, головки 1–3")
        self.led_home = Led("Базирование (Home) выполнено")
        self.led_cal = Led("Высоты сопел откалиброваны")
        self.led_bed = Led("Стол: нагрев выключен")
        for w in (self.led_b1, self.led_b2, self.led_home, self.led_cal, self.led_bed):
            ready.add(w)
        ready.body.addStretch(1)
        rb = QtWidgets.QHBoxLayout()
        rb.addWidget(button("⌂  Home", None, lambda: ctx.link.send_many(home_commands(ctx)),
                            "Базирование X, Y и Z выбранных головок (невыбранные головки не двигаются)"))
        rb.addWidget(button("Калибровка", None, lambda: ctx.navigate("calib")))
        ready.add(rb)
        row1.addWidget(ready, 2)
        lay.addLayout(row1)

        # ── ряд 2: головки ──
        heads = Card("Головки", "Выбранные печатают одновременно: одинаковые Z и E, Z каждой — со своей поправкой")
        heads.add(HeadChips(ctx))
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(16)
        for i in range(config.N_HEADS):
            grid.addWidget(HeadCard(ctx, i + 1, compact=True), i // 3, i % 3)
        heads.add(grid)
        lay.addWidget(heads)

        # ── ряд 3: термостол, стол, координаты ──
        row3 = QtWidgets.QHBoxLayout()
        row3.setSpacing(20)
        row3.addWidget(BedCard(ctx), 1)

        table = Card("Стол")
        tt = QtWidgets.QHBoxLayout()
        self.t_axes = []
        for a in config.TABLE_AXES:
            t = Tile(f"{a['name']}, {config.TABLE_UNIT}", "—", "MidValue", reserve="-000.0")
            self.t_axes.append(t)
            tt.addWidget(t)
        table.add(tt)
        table.body.addStretch(1)
        table.add(button("Управление столом", None, lambda: ctx.navigate("table")))
        row3.addWidget(table, 1)

        pos = Card("Координаты")
        self.cs_pill = Pill("СК: —", "idle", reserve=[f"СК: {n}" for n in COORD_SYSTEMS_SHORT.values()])
        pos.add_to_header(self.cs_pill)
        pg = QtWidgets.QGridLayout()
        pg.setHorizontalSpacing(18)
        pg.setVerticalSpacing(6)
        for c, a in enumerate("XYZ"):
            pg.addWidget(label(f"{a}, мм", "TileName"), 0, c + 1)
        self.coord_rows = {}
        for r, (key, name) in enumerate((("cur", "Текущая СК"), ("tool", "Печать"), ("mach", "Машина"))):
            pg.addWidget(label(name, "Muted"), r + 1, 0)
            vals = []
            for c in range(3):
                v = ValueLabel("—", "-000.00", "MidValue", Qt.AlignRight | Qt.AlignVCenter)
                pg.addWidget(v, r + 1, c + 1)
                vals.append(v)
            self.coord_rows[key] = vals
        pg.setColumnStretch(0, 1)
        pos.add(pg)
        pos.body.addStretch(1)
        pb = QtWidgets.QHBoxLayout()
        pb.addWidget(button("Ручное управление", None, lambda: ctx.navigate("manual")))
        pb.addWidget(button("В точку 0", None, lambda: ctx.link.send(Cmd.MOVE_TO_ZERO)))
        pos.add(pb)
        row3.addWidget(pos, 2)

        lay.addLayout(row3)
        lay.addStretch(1)

        ctx.link.state_changed.connect(self._on_state)
        ctx.link.homed_changed.connect(lambda ok: self.led_home.set(ok))
        ctx.link.offsets_changed.connect(lambda *_: self._cal())
        ctx.heads.mask_changed.connect(lambda _m: self._cal())
        ctx.job.program_changed.connect(lambda _: self._refresh_job())
        ctx.job.status_changed.connect(lambda _: self._refresh_job())
        ctx.job.progress.connect(lambda *_: self._refresh_job())
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(1000)
        self._refresh_job()
        self._cal()

    def _tick(self):
        self._refresh_job()
        now = time.monotonic()
        for led, b in ((self.led_b1, 1), (self.led_b2, 2)):
            led.set(self.ctx.link.connected and now - self.ctx.link.last_rx.get(b, 0) < 2.0)

    def _cal(self):
        offs, cal = self.ctx.link.offsets, self.ctx.link.calibrated
        heads = config.heads_of(self.ctx.heads.mask)
        ok = bool(heads) and all(cal >> (n - 1) & 1 for n in heads)
        known = bool(heads) and all(offs[n - 1] is not None for n in heads)
        self.led_cal.set(ok, warn=known and not ok)

    def _refresh_job(self):
        job = self.ctx.job
        self.job_pill.set(Job.TITLES[job.status], Job.LEVELS[job.status])
        p = job.program
        if p:
            self.job_name.set_text(job.name)
            self.job_info.set_text(
                f"{len(p.layers)} слоёв · оценка {gcode.fmt_duration(job.total_estimate())}"
                f" при скорости {self.ctx.settings.speed_pct} % · головки {config.mask_text(self.ctx.heads.mask)}")
            self.t_layers.set(str(len(p.layers)))
        self.bar.setValue(int(job.fraction * 1000))
        active = job.active
        self.b_stop.setEnabled(active)
        self.b_start.setEnabled(bool(p) and not active)
        if job.started_at:
            self.t_elapsed.set(gcode.fmt_duration(job.elapsed()))
            self.t_left.set(gcode.fmt_duration(job.remaining()) if p and active else "—")

    def _on_state(self, board, st):
        if board == 1:
            for key, xyz in (("cur", (st.x, st.y, st.z)), ("tool", (st.tx, st.ty, st.tz)),
                             ("mach", (st.mx, st.my, st.mz))):
                for lbl, v in zip(self.coord_rows[key], xyz):
                    lbl.setText(f"{v:.2f}")
            level = {"AUTO": "ok", "MANUAL": "info", "CURRENT": "warn", "INTERNAL": "warn"}.get(st.coord_sys, "idle")
            self.cs_pill.set(f"СК: {coord_system_short(st.coord_sys)}", level)
            self.cs_pill.setToolTip(coord_system_name(st.coord_sys))
        if board == 2:
            for t, v in zip(self.t_axes, st.table):
                t.set("—" if v is None else f"{v:.1f}")
        if board == config.BED_BOARD:
            bed = self.ctx.bed
            t = self.ctx.link.bed_temp()
            reached = bed.on and abs(t - bed.setpoint) <= 1
            self.led_bed.set(reached, warn=bed.on)
            text = "Стол: нагрет" if reached else ("Стол: нагревается" if bed.on else "Стол: нагрев выключен")
            if self.led_bed.lbl.text() != text:
                self.led_bed.lbl.setText(text)

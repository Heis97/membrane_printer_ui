"""Стол и гидравлика: поворотный стол (оси A и B платы 2), термостол, реле насосов и клапанов."""
from __future__ import annotations

from PyQt5 import QtWidgets

from .. import config
from ..context import Ctx
from ..protocol import Cmd
from ..theme import BRAND
from ..widgets import Card, HoldButton, Segmented, Stepper, Tile, ToggleButton, button, label
from .components import BedCard, page_layout

HOLD_DEG = 100000.0             # «пока держишь»: ход заведомо больше, стоп — S0


class AxisRow(QtWidgets.QWidget):
    """Одна ось стола: угол, поворот кнопками, «домой», поворот в заданный угол."""

    def __init__(self, ctx: Ctx, index: int, panel: "TablePanel"):
        super().__init__()
        self.ctx, self.i, self.panel = ctx, index, panel
        self.ax = config.TABLE_AXES[index]
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self.cur = Tile(f"{self.ax['name']} ({self.ax['key']}), °", "—", "CoordValue", reserve="-000.0")
        self.cur.setMinimumWidth(230)
        lay.addWidget(self.cur)
        self.b_neg = HoldButton("◀  −", lambda s: self._jog(s, -1), kind="jog")
        self.b_pos = HoldButton("+  ▶", lambda s: self._jog(s, 1), kind="jog")
        for b in (self.b_neg, self.b_pos):
            b.setMinimumWidth(130)
            lay.addWidget(b)
        lay.addWidget(button("⌂", None, lambda: ctx.link.send(Cmd.table_home(self.ax)),
                             f"Поиск нуля оси {self.ax['key']}"))
        lay.addSpacing(16)
        lay.addWidget(label("В угол", "Muted"))
        self.target = Stepper(0.0, self.ax["min"], self.ax["max"], 1.0, " °", 1)
        lay.addWidget(self.target, 1)
        lay.addWidget(button("Повернуть", "primary", self._goto,
                             f"Программа «G1 {self.ax['key']}…» — абсолютный угол"))

    def _jog(self, pressed: bool, direction: int):
        s = self.ctx.settings
        if self.panel.mode.value() == "step":
            if pressed:
                self.ctx.link.send_many(Cmd.table_step(self.ax, direction * s.table_step, s.table_speed))
            return
        if pressed:
            self.ctx.link.send_many(Cmd.table_step(self.ax, direction * HOLD_DEG, s.table_speed))
        else:
            self.ctx.link.send(Cmd.table_stop(self.ax))

    def _goto(self):
        v = self.target.value()
        a, b = (v, None) if self.ax["key"] == "A" else (None, v)
        self.ctx.link.send_many(Cmd.table_goto(a, b, self.ctx.settings.table_speed))

    def set_angle(self, v):
        self.cur.set("—" if v is None else f"{v:.1f}")


class TablePanel(Card):
    def __init__(self, ctx: Ctx):
        super().__init__("Поворотный стол", "Плата 2, оси X1 и X2. В программе — слова A и B: G1 A30 B-10")
        self.ctx = ctx
        self.setStyleSheet(f"QFrame#Card {{ border-top: 6px solid {BRAND['magenta']}; }}")
        s = ctx.settings
        g = QtWidgets.QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(10)
        g.addWidget(label("Скорость", "Muted"), 0, 0)
        self.speed = Stepper(s.table_speed, config.TABLE_SPEED_MIN, config.TABLE_SPEED_MAX, 1.0, " °/с", 1)
        self.speed.valueChanged.connect(self._speed)
        g.addWidget(self.speed, 0, 1)
        g.addWidget(label("Режим", "Muted"), 1, 0)
        self.mode = Segmented([("Пока держишь", "hold"), ("На шаг", "step")], "hold")
        self.mode.changed.connect(lambda _m: self._sync())
        g.addWidget(self.mode, 1, 1)
        g.addWidget(label("Шаг", "Muted"), 2, 0)
        self.step = Segmented([(f"{v:g}°", v) for v in config.TABLE_STEPS], s.table_step)
        self.step.changed.connect(self._step)
        g.addWidget(self.step, 2, 1)
        g.setColumnStretch(1, 1)
        self.add(g)
        self.rows = [AxisRow(ctx, i, self) for i in range(len(config.TABLE_AXES))]
        for r in self.rows:
            self.add(r)
        br = QtWidgets.QHBoxLayout()
        br.addWidget(button("Обе оси в 0°", None,
                            lambda: ctx.link.send_many(Cmd.table_goto(0.0, 0.0, ctx.settings.table_speed))))
        br.addWidget(button("■  Стоп стола", "danger",
                            lambda: ctx.link.send_many([Cmd.table_stop(a) for a in config.TABLE_AXES])))
        br.addStretch(1)
        self.add(br)
        ctx.link.state_changed.connect(self._on_state)
        self._sync()

    def _speed(self, v):
        self.ctx.settings.table_speed = float(v)
        self.ctx.settings.save()

    def _step(self, v):
        self.ctx.settings.table_step = float(v)
        self.ctx.settings.save()

    def _sync(self):
        self.step.setEnabled(self.mode.value() == "step")

    def _on_state(self, board, st):
        if board == 2:
            for r, v in zip(self.rows, st.table):
                r.set_angle(v)


class HydraulicsCard(Card):
    """Реле насосов и клапанов (выходы плат, M581). Состав каналов — config.HYDRAULICS."""

    def __init__(self, ctx: Ctx):
        super().__init__("Гидравлика", "Реле клапанов и насосов. Каналы задаются в config.HYDRAULICS")
        self.ctx = ctx
        self.setStyleSheet(f"QFrame#Card {{ border-top: 6px solid {BRAND['blue']}; }}")
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(12)
        self.toggles = []
        for i, ch in enumerate(config.HYDRAULICS):
            icon = "⛲" if ch["kind"] == "pump" else "⧓"
            t = ToggleButton(f"{icon}  {ch['name']}", lambda on, k=i: ctx.hydro.set(k, on))
            t.setToolTip(f"Плата {ch['board']}, выход {ch['pin']} (num{ch['board']} M581 I{ch['pin']})")
            t.setMinimumHeight(72)
            self.toggles.append(t)
            grid.addWidget(t, i // 2, i % 2)
        self.add(grid)
        self.body.addStretch(1)
        self.add(button("Выключить всё", "danger", ctx.hydro.all_off))
        ctx.hydro.changed.connect(lambda k, on: self.toggles[k].set_silent(on))


class TablePage(QtWidgets.QWidget):
    title = "Стол и гидравлика"

    def __init__(self, ctx: Ctx):
        super().__init__()
        self.ctx = ctx
        _, lay = page_layout(self)
        lay.addWidget(TablePanel(ctx))
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(20)
        row.addWidget(BedCard(ctx), 1)
        row.addWidget(HydraulicsCard(ctx), 2)
        lay.addLayout(row)
        lay.addStretch(1)

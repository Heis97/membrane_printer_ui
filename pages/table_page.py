"""Стол и гидравлика: стол (два мотора платы 2, только убрать / вернуть), термостол, реле насосов и клапанов."""
from __future__ import annotations

from PyQt5 import QtWidgets

from .. import config
from ..context import Ctx
from ..protocol import Cmd
from ..theme import BRAND
from ..widgets import Card, HoldButton, Segmented, Stepper, Tile, ToggleButton, button, label
from .components import BedCard, page_layout

HOLD_MM = 100000.0              # «пока держишь»: ход заведомо больше, стоп — S0


class TablePanel(Card):
    """Стол: два мотора платы 2 ходят всегда вместе. Только убрать / вернуть — в печати не участвует."""

    def __init__(self, ctx: Ctx):
        super().__init__("Стол", "Плата 2, два мотора (порты X и Y) — всегда вместе. "
                                 "Положения «рабочее» и «убран» — в настройках шлюза (table_work_mm, table_away_mm)")
        self.ctx = ctx
        self.setStyleSheet(f"QFrame#Card {{ border-top: 6px solid {BRAND['magenta']}; }}")
        s = ctx.settings

        # положения двух моторов
        tiles = QtWidgets.QHBoxLayout()
        tiles.setSpacing(12)
        self.tiles = []
        for a in config.TABLE_AXES:
            t = Tile(f"{a['name']}, {config.TABLE_UNIT}", "—", "CoordValue", reserve="-0000.0")
            t.setMinimumWidth(230)
            self.tiles.append(t)
            tiles.addWidget(t)
        tiles.addStretch(1)
        self.add(tiles)

        # главные кнопки
        main = QtWidgets.QHBoxLayout()
        main.setSpacing(12)
        main.addWidget(button("Рабочее положение", "primary", lambda: ctx.link.send(Cmd.TABLE_WORK),
                              "main M653 W — оба мотора в table_work_mm"))
        main.addWidget(button("Убрать стол", "primary", lambda: ctx.link.send(Cmd.TABLE_AWAY),
                              "main M653 A — оба мотора в table_away_mm"))
        main.addWidget(button("⌂  Базирование стола", None, lambda: ctx.link.send(Cmd.TABLE_HOME),
                              "main M654 — каждый мотор до своего концевика"))
        main.addWidget(button("■  Стоп стола", "danger", lambda: ctx.link.send_many(Cmd.table_stop())))
        main.addStretch(1)
        self.add(main)

        # ручное движение обоих моторов
        g = QtWidgets.QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(10)
        g.addWidget(label("Скорость", "Muted"), 0, 0)
        self.speed = Stepper(s.table_speed, config.TABLE_SPEED_MIN, config.TABLE_SPEED_MAX, 1.0,
                             f" {config.TABLE_UNIT}/с", 1)
        self.speed.valueChanged.connect(self._speed)
        g.addWidget(self.speed, 0, 1)
        g.addWidget(label("Режим", "Muted"), 1, 0)
        self.mode = Segmented([("Пока держишь", "hold"), ("На шаг", "step")], "hold")
        self.mode.changed.connect(lambda _m: self._sync())
        g.addWidget(self.mode, 1, 1)
        g.addWidget(label("Шаг", "Muted"), 2, 0)
        self.step = Segmented([(f"{v:g} {config.TABLE_UNIT}", v) for v in config.TABLE_STEPS],
                              s.table_step if s.table_step in config.TABLE_STEPS else config.TABLE_STEPS[2])
        self.step.changed.connect(self._step)
        g.addWidget(self.step, 2, 1)
        g.setColumnStretch(1, 1)
        self.add(g)

        jog = QtWidgets.QHBoxLayout()
        jog.setSpacing(12)
        self.b_neg = HoldButton("◀  −", lambda p: self._jog(p, -1), kind="jog")
        self.b_pos = HoldButton("+  ▶", lambda p: self._jog(p, 1), kind="jog")
        for b in (self.b_neg, self.b_pos):
            b.setMinimumWidth(130)
            jog.addWidget(b)
        jog.addSpacing(16)
        jog.addWidget(label("В положение", "Muted"))
        self.target = Stepper(0.0, config.TABLE_AXES[0]["min"], config.TABLE_AXES[0]["max"], 1.0,
                              f" {config.TABLE_UNIT}", 1)
        jog.addWidget(self.target, 1)
        jog.addWidget(button("Переместить", None, lambda: ctx.link.send(Cmd.table_goto(self.target.value())),
                             "main M653 <мм> — оба мотора в это положение"))
        self.add(jog)

        ctx.link.state_changed.connect(self._on_state)
        self._sync()

    def _jog(self, pressed: bool, direction: int):
        s = self.ctx.settings
        if self.mode.value() == "step":
            if pressed:
                self.ctx.link.send_many(Cmd.table_step(direction * s.table_step, s.table_speed))
            return
        if pressed:
            self.ctx.link.send_many(Cmd.table_step(direction * HOLD_MM, s.table_speed))
        else:
            self.ctx.link.send_many(Cmd.table_stop())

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
            for t, v in zip(self.tiles, st.table):
                t.set("—" if v is None else f"{v:.1f}")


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

"""Ручное управление: каретка XY, Z выбранных головок или одной, выдавливание, зажимы, ноль."""
from __future__ import annotations

from PyQt5 import QtWidgets

from .. import config, extrusion
from ..context import Ctx
from ..protocol import Cmd, coord_system_name, coord_system_short
from ..widgets import Card, ElidedLabel, HoldButton, JogPad, Segmented, Stepper, Tile, ValueLabel, button, label
from .components import HeadCard, HeadChips, home_commands, page_layout

_XY_AXES = {0: ("X", 1), 1: ("X", -1), 2: ("Y", 1), 3: ("Y", -1)}     # код M611 → ось, знак


def jog_handlers(ctx: Ctx):
    """Обработчики кнопок крестовины для обоих режимов (настройка jog_mode).

    «Пока держишь» — M611 (шлюз двигает к точке в 100 мм, отпускание — M597 2).
    «Шаг» — короткая программа в текущей СК: G1 на выбранный шаг (Cmd.jog_step).
    """
    def step_ok() -> bool:
        return not ctx.job.active

    def xy(direction: int, pressed: bool):
        s = ctx.settings
        if s.jog_mode == "step":
            if pressed and step_ok():
                axis, sign = _XY_AXES[direction]
                ctx.link.send_many(Cmd.jog_step(axis, sign * s.jog_step, s.jog_speed))
            return
        ctx.link.send_many(Cmd.jog_start(direction) if pressed else [Cmd.JOG_STOP])

    def z(direction: int, pressed: bool):
        """Z всех выбранных головок: каждая сдвигается на одно и то же расстояние от своего положения
        (моторы напрямую, M587 S) — как кнопки Z в карточках. Через траекторию шлюза (G1 Z / M611)
        Z задаётся абсолютно, «Z ведущей + поправка», и головки, сдвинутые по одной, рывком
        возвращались бы к высоте ведущей. Перед следующим движением по траектории шлюз выровняет их сам."""
        s = ctx.settings
        mask = ctx.heads.mask
        v = min(s.jog_speed, config.Z_GROUP_SPEED_MAX)
        if s.jog_mode == "step":
            if pressed and step_ok():
                ctx.link.send_many(Cmd.heads_z(mask, direction * s.jog_step, v))
            return
        if pressed:
            ctx.link.send_many(Cmd.heads_z(mask, direction * config.Z_TRAVEL_HOLD, v))
        else:
            ctx.link.send_many(Cmd.heads_z_stop(mask))

    return xy, z


class JogSettings(QtWidgets.QWidget):
    """Скорость перемещения (M610), режим и шаг. Общие настройки для «Ручного» и «Калибровки»."""

    def __init__(self, ctx: Ctx, stacked: bool = False):
        """stacked — подписи над полями (узкая колонка рядом с крестовиной на «Ручном»)."""
        super().__init__()
        self.ctx = ctx
        s = ctx.settings
        g = QtWidgets.QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(8 if stacked else 10)
        self.speed = Stepper(s.jog_speed, config.JOG_SPEED_MIN, config.JOG_SPEED_MAX, 0.5, " мм/с", 1)
        self.speed.valueChanged.connect(self._speed)
        self.mode = Segmented([("Пока держишь", "hold"), ("На шаг", "step")], s.jog_mode)
        self.mode.changed.connect(self._mode)
        unit = "" if stacked else " мм"                      # в узкой колонке «мм» — в подписи
        self.step = Segmented([(f"{v:g}{unit}", v) for v in config.JOG_STEPS], s.jog_step)
        self.step.changed.connect(self._step)
        rows = (("Скорость", self.speed), ("Режим", self.mode), ("Шаг, мм" if stacked else "Шаг", self.step))
        for i, (name, w) in enumerate(rows):
            if stacked:
                g.addWidget(label(name, "Muted"), 2 * i, 0)
                g.addWidget(w, 2 * i + 1, 0)
            else:
                g.addWidget(label(name, "Muted"), i, 0)
                g.addWidget(w, i, 1)
        g.setColumnStretch(0 if stacked else 1, 1)
        if stacked:
            g.setRowStretch(2 * len(rows), 1)
        self._sync_step()

    def _speed(self, v: float):
        self.ctx.settings.jog_speed = round(float(v), 2)
        self.ctx.settings.save()
        self.ctx.link.send(Cmd.jog_speed(v))

    def _mode(self, m: str):
        self.ctx.settings.jog_mode = m
        self.ctx.settings.save()
        self._sync_step()

    def _step(self, v: float):
        self.ctx.settings.jog_step = float(v)
        self.ctx.settings.save()

    def _sync_step(self):
        self.step.setEnabled(self.ctx.settings.jog_mode == "step")

    def showEvent(self, e):                        # настройку могли поменять на другом экране
        s = self.ctx.settings
        self.speed.set_value(s.jog_speed)
        self.mode.set_value(s.jog_mode)
        self.step.set_value(s.jog_step)
        self._sync_step()
        super().showEvent(e)


class ExtrudeCard(Card):
    """Ручная экструзия: расход в мл/мин, «пока держишь» или на объём.

    Кому: «Выбранные» — всем головкам из маски сразу (у каждой свой шприц — свой ход и скорость),
    или одной головке. Поршни двигает прошивка напрямую: M587 I<мотор E> M<мм/с> S<ход мм>.
    """

    def __init__(self, ctx: Ctx):
        super().__init__("Экструзия")
        self.ctx = ctx
        s = ctx.settings
        self.target = 0                                   # 0 — выбранные, 1..6 — одна головка
        self.info = ElidedLabel("", "Muted")
        self.add_to_header(self.info)

        who = QtWidgets.QHBoxLayout()
        who.setSpacing(16)
        who.addWidget(label("Головки", "Muted"))
        self.who = Segmented([("Выбранные", 0)] + [(str(n), n) for n in range(1, config.N_HEADS + 1)], 0)
        self.who.changed.connect(self._who)
        who.addWidget(self.who, 1)
        self.add(who)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(16)
        top.addWidget(label("Расход", "Muted"))
        self.rate = Stepper(s.extrude_rate, config.EXTRUDE_RATE_MIN, config.EXTRUDE_RATE_MAX,
                            config.EXTRUDE_RATE_STEP, " мл/мин", 3)
        self.rate.valueChanged.connect(self._rate)
        top.addWidget(self.rate, 2)
        self.rate_quick = Segmented([(f"{v:g}", v) for v in config.EXTRUDE_RATE_PRESETS], s.extrude_rate)
        self.rate_quick.changed.connect(self._rate_preset)
        top.addWidget(self.rate_quick, 3)
        top.addSpacing(12)
        self.mode = Segmented([("Пока держишь", "hold"), ("На объём", "volume")], s.extrude_mode)
        self.mode.changed.connect(self._mode)
        top.addWidget(self.mode, 2)
        self.add(top)

        mid = QtWidgets.QHBoxLayout()
        mid.setSpacing(16)
        mid.addWidget(label("Объём, мкл", "Muted"))
        self.volume = Segmented([(f"{v:g}", float(v)) for v in config.EXTRUDE_VOLUMES_UL], float(s.extrude_volume))
        self.volume.changed.connect(self._volume)
        mid.addWidget(self.volume, 3)
        self.calc = ValueLabel("", "00 мин 00 с на головку", "Muted")
        mid.addWidget(self.calc)
        self.add(mid)

        bot = QtWidgets.QHBoxLayout()
        bot.setSpacing(10)
        self.b_out = HoldButton("▼  Выдавить", lambda p: self._press(p, 1))
        self.b_in = HoldButton("▲  Втянуть", lambda p: self._press(p, -1))
        self.b_stop = button("■  Стоп", None, self._stop)
        for b in (self.b_out, self.b_in, self.b_stop):
            bot.addWidget(b, 1)
        self.add(bot)

        ctx.heads.mask_changed.connect(lambda _m: self._refresh())
        self._refresh()

    def _heads(self) -> list[int]:
        return [self.target] if self.target else config.heads_of(self.ctx.heads.mask)

    def _refresh(self):
        heads = self._heads()
        ok = bool(heads)
        if ok:
            sy = sorted({self.ctx.settings.heads[n - 1].syringe_ml for n in heads})
            self.info.set_text(f"Головки {', '.join(map(str, heads))} · шприц {', '.join(map(str, sy))} мл")
        else:
            self.info.set_text("Не выбрано ни одной головки")
        for b in (self.b_out, self.b_in):
            b.setEnabled(ok)
        vol_mode = self.ctx.settings.extrude_mode == "volume"
        self.volume.setEnabled(vol_mode)
        lim = min((extrusion.max_rate_ml_min(self.ctx.settings.heads[n - 1].syringe_ml) for n in heads),
                  default=0.0) if ok else 0.0
        q = self.ctx.settings.extrude_rate
        over = ok and q > lim
        if ok and vol_mode:
            v = self.ctx.settings.extrude_volume
            t = extrusion.fmt_duration(extrusion.duration_s(v, min(q, lim)))
            self.calc.setText(f"{t} на головку" + (f" · расход ограничен {lim:.1f} мл/мин" if over else ""))
        else:
            self.calc.setText(f"расход ограничен {lim:.1f} мл/мин (предел поршня)" if over else "")

    def _press(self, pressed: bool, direction: int):
        s = self.ctx.settings
        heads = self._heads()
        if s.extrude_mode == "volume" and not pressed:
            return
        if not pressed:
            self._stop()
            return
        cmds = []
        for n in heads:
            ml = s.heads[n - 1].syringe_ml
            v = extrusion.speed_mm_s(s.extrude_rate, ml)
            dist = extrusion.travel_mm(s.extrude_volume, ml) if s.extrude_mode == "volume" else 100000.0
            cmds += Cmd.head_e(n, direction * dist, v)
        self.ctx.link.send_many(cmds)

    def _stop(self):
        self.ctx.link.send_many([Cmd.head_e_stop(n) for n in range(1, config.N_HEADS + 1)])

    def _who(self, v):
        self.target = int(v)
        self._refresh()

    def _rate_preset(self, v: float):
        self.rate.set_value(v)
        self._rate(v)

    def _rate(self, v: float):
        self.ctx.settings.extrude_rate = round(float(v), 4)
        self.ctx.settings.save()
        self._refresh()

    def _mode(self, m: str):
        self.ctx.settings.extrude_mode = m
        self.ctx.settings.save()
        self._refresh()

    def _volume(self, v: float):
        self.ctx.settings.extrude_volume = float(v)
        self.ctx.settings.save()
        self._refresh()

    def showEvent(self, e):
        self._refresh()
        super().showEvent(e)


class ManualPage(QtWidgets.QWidget):
    title = "Ручное управление"

    def __init__(self, ctx: Ctx):
        super().__init__()
        self.ctx = ctx
        _, lay = page_layout(self)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(16)

        jog = Card("Перемещение", "Z двигает все выбранные головки вместе")
        jog.setToolTip("«Пока держишь» — каретка движется, пока кнопка нажата.\n"
                       "«На шаг» — одно нажатие сдвигает на выбранный шаг.\n"
                       "Z — все выбранные головки; Z одной головки — кнопки в её карточке.")
        xy, z = jog_handlers(ctx)
        jr = QtWidgets.QHBoxLayout()
        jr.setSpacing(16)
        jr.addWidget(JogPad(xy, z, on_home=lambda: ctx.link.send_many(home_commands(ctx)), size=96, compact=True))
        jr.addWidget(JogSettings(ctx, stacked=True), 1)
        jog.add(jr)
        jog.body.addStretch(1)
        row.addWidget(jog, 0)

        pos = Card("Координаты")
        self.cs_lbl = ValueLabel("СК: —", "СК: Машинная", "Muted")
        pos.add_to_header(self.cs_lbl)
        g = QtWidgets.QHBoxLayout()
        g.setSpacing(14)
        self.tx, self.ty, self.tz = (Tile(f"{a}, мм", "0.00", "CoordValue", reserve="-000.00") for a in "XYZ")
        for t in (self.tx, self.ty, self.tz):
            g.addWidget(t, 1)
        pos.add(g)
        res = "X -000.00  Y -000.00  Z -000.00"
        self.m_lbl = ValueLabel("Машина: —", "Машина: " + res, "Muted")
        self.t_lbl = ValueLabel("Печать: —", "Печать:  " + res, "Muted")
        pos.add(self.m_lbl)
        pos.add(self.t_lbl)
        pos.body.addStretch(1)
        hs = QtWidgets.QHBoxLayout()
        hs.setSpacing(12)
        hs.addWidget(label("Скорость Home, мм/с (Z)", "Muted"))
        self.home_speed = Stepper(ctx.settings.home_speed, config.HOME_SPEED_MIN, config.HOME_SPEED_MAX,
                                  0.5, " мм/с", 1)
        self.home_speed.setToolTip("Скорость поиска концевиков Z при Home (все кнопки «Home»). Пульт ставит её "
                                   "моторам Z на время Home и потом возвращает v_def из настроек шлюза. "
                                   "X и Y ищутся со своей скоростью v_def1")
        self.home_speed.valueChanged.connect(self._home_speed)
        hs.addWidget(self.home_speed, 1)
        pos.add(hs)
        zr = QtWidgets.QGridLayout()
        zr.setHorizontalSpacing(12)
        zr.setVerticalSpacing(12)
        zr.addWidget(button("Установить 0 здесь", None, self._set_zero,
                            "Подведите сопла выбранных головок к точке печати (Z каждой — своими кнопками) и "
                            "нажмите: здесь станет ноль, и каждая головка запомнит свою высоту. Печать "
                            "переключается в ручную СК (без поправок AUTO)"), 0, 0)
        zr.addWidget(button("Перейти в 0", None, lambda: ctx.link.send(Cmd.MOVE_TO_ZERO)), 0, 1)
        zr.addWidget(button("Сбросить ноль", None, ctx.link.reset_zero,
                            "Ноль ручной СК — в ноль машины"), 1, 0)
        zr.addWidget(button("⌂  Home — базирование", "primary", lambda: ctx.link.send_many(home_commands(ctx)),
                            "X, Y и Z выбранных головок (невыбранные головки не двигаются)"), 1, 1)
        pos.add(zr)
        row.addWidget(pos, 1)
        lay.addLayout(row)

        heads = Card("Головки", "Цветные кнопки — какие головки печатают и двигаются по Z вместе")
        heads.add(HeadChips(ctx, size=64))
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(16)
        for i in range(config.N_HEADS):
            grid.addWidget(HeadCard(ctx, i + 1, compact=True, z_jog=True), i // 3, i % 3)
        heads.add(grid)
        lay.addWidget(heads)
        lay.addWidget(ExtrudeCard(ctx))
        lay.addStretch(1)

        ctx.link.state_changed.connect(self._on_state)

    def _set_zero(self):
        # печатать от этого нуля: ручная СК, Z каждой головки — как выставили
        if self.ctx.settings.autocalibration:
            self.ctx.settings.autocalibration = False
            self.ctx.settings.save()
            self.ctx.link.send(Cmd.autocalibration(False))
        self.ctx.link.send(Cmd.SET_ZERO)

    def _home_speed(self, v: float):
        self.ctx.settings.home_speed = round(float(v), 2)
        self.ctx.settings.save()

    def _on_state(self, board, st):
        if board != 1:
            return
        self.tx.set(f"{st.x:.2f}")
        self.ty.set(f"{st.y:.2f}")
        self.tz.set(f"{st.z:.2f}")
        self.cs_lbl.setText(f"СК: {coord_system_short(st.coord_sys)}")
        self.cs_lbl.setToolTip(coord_system_name(st.coord_sys))
        self.m_lbl.setText(f"Машина: X {st.mx:.2f}  Y {st.my:.2f}  Z {st.mz:.2f}")
        self.t_lbl.setText(f"Печать:  X {st.tx:.2f}  Y {st.ty:.2f}  Z {st.tz:.2f}")

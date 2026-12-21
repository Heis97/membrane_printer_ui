"""Стол и гидравлика: стол (два мотора платы 2, вместе или по отдельности), термостол, реле насосов и клапанов."""
from __future__ import annotations

from PyQt5 import QtWidgets

from .. import config, printer_settings
from ..context import Ctx
from ..protocol import Cmd
from ..theme import BRAND
from ..widgets import Card, HoldButton, Segmented, Stepper, Tile, ToggleButton, button, label
from .components import BedCard, page_layout

HOLD_MM = 100000.0              # «пока держишь»: ход заведомо больше, стоп — S0
BOTH = "both"                   # выбор моторов стола: оба / 0 / 1


class TablePanel(Card):
    """Стол: два мотора платы 2. Убрать / вернуть — оба вместе (через шлюз); ручное движение,
    «в положение» и базирование — оба одновременно или один выбранный мотор (прямо на плату, M587)."""

    def __init__(self, ctx: Ctx):
        super().__init__("Стол", "Плата 2, два мотора (порты X и Y). Ручное движение и базирование — "
                                 "оба сразу или каждый мотор отдельно. Положения «рабочее» и «убран» — "
                                 "в настройках шлюза (table_work_mm, table_away_mm)")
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
        self.b_home = button("⌂  Базирование стола", None, self._home,
                             "Выбранные моторы одновременно, каждый до своего концевика "
                             "(num2 M587 I<n> H), со скоростью из поля «Скорость»")
        main.addWidget(self.b_home)
        main.addWidget(button("■  Стоп стола", "danger", lambda: ctx.link.send_many(Cmd.table_stop()),
                              "Останавливает оба мотора, какой бы ни был выбран"))
        main.addStretch(1)
        self.add(main)

        # ручное движение: оба мотора или один
        g = QtWidgets.QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(10)
        g.addWidget(label("Моторы", "Muted"), 0, 0)
        self.motors = Segmented([("Оба вместе", BOTH)] +
                                [(a["name"].split(",")[-1].strip().capitalize(), k)
                                 for k, a in enumerate(config.TABLE_AXES)], BOTH)
        self.motors.changed.connect(lambda _v: self._sync())
        g.addWidget(self.motors, 0, 1)
        r0 = 1
        g.addWidget(label("Скорость", "Muted"), r0, 0)
        self.speed = Stepper(s.table_speed, config.TABLE_SPEED_MIN, config.TABLE_SPEED_MAX, 1.0,
                             f" {config.TABLE_UNIT}/с", 1)
        self.speed.valueChanged.connect(self._speed)
        g.addWidget(self.speed, r0, 1)
        g.addWidget(label("Режим", "Muted"), r0 + 1, 0)
        self.mode = Segmented([("Пока держишь", "hold"), ("На шаг", "step")], "hold")
        self.mode.changed.connect(lambda _m: self._sync())
        g.addWidget(self.mode, r0 + 1, 1)
        g.addWidget(label("Шаг", "Muted"), r0 + 2, 0)
        self.step = Segmented([(f"{v:g} {config.TABLE_UNIT}", v) for v in config.TABLE_STEPS],
                              s.table_step if s.table_step in config.TABLE_STEPS else config.TABLE_STEPS[2])
        self.step.changed.connect(self._step)
        g.addWidget(self.step, r0 + 2, 1)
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
        jog.addWidget(button("Переместить", None, self._goto,
                             "Выбранные моторы в это положение (num2 M587 I<n> P<мм>), скорость из поля «Скорость»"))
        self.add(jog)

        ctx.link.state_changed.connect(self._on_state)
        self._sync()

    def _sel(self):
        """Выбранные моторы: None — оба, иначе [индекс]."""
        v = self.motors.value()
        return None if v in (None, BOTH) else [v]

    def _jog(self, pressed: bool, direction: int):
        s = self.ctx.settings
        sel = self._sel()
        if self.mode.value() == "step":
            if pressed:
                self.ctx.link.send_many(Cmd.table_step(direction * s.table_step, s.table_speed, sel))
            return
        if pressed:
            self.ctx.link.send_many(Cmd.table_step(direction * HOLD_MM, s.table_speed, sel))
        else:
            self.ctx.link.send_many(Cmd.table_stop())       # отпустил — стоп обоих, на всякий случай

    def _goto(self):
        self.ctx.link.send_many(Cmd.table_motor_goto(self.target.value(), self.ctx.settings.table_speed, self._sel()))

    def _home(self):
        self.ctx.link.send_many(Cmd.table_motor_home(self.ctx.settings.table_speed, self._sel()))

    def _speed(self, v):
        self.ctx.settings.table_speed = float(v)
        self.ctx.settings.save()

    def _step(self, v):
        self.ctx.settings.table_step = float(v)
        self.ctx.settings.save()

    def _sync(self):
        self.step.setEnabled(self.mode.value() == "step")
        sel = self._sel()
        self.b_home.setText("⌂  Базирование стола" if sel is None
                            else f"⌂  Базирование: мотор {sel[0] + 1}")
        for k, t in enumerate(self.tiles):            # подсветить плитки выбранных моторов
            t.setEnabled(sel is None or k in sel)

    def _on_state(self, board, st):
        if board == 2:
            for t, v in zip(self.tiles, st.table):
                t.set("—" if v is None else f"{v:.1f}")


class ClampCard(Card):
    """Прижим стола: серво 3 и 4 платы 2. «Прижать» / «Отпустить» — положения из настроек шлюза;
    ручная доводка — M577 I<n> V<ед.>; текущее положение можно запомнить в настройках шлюза."""

    def __init__(self, ctx: Ctx):
        super().__init__("Прижим стола", "Серво 3 и 4 платы 2. Единицы — как в настройках шлюза "
                                         "(1 ед. = 10 мкс импульса, 150 ≈ середина хода)")
        self.ctx = ctx
        self.setStyleSheet(f"QFrame#Card {{ border-top: 6px solid {BRAND['magenta']}; }}")
        n = len(config.TABLE_CLAMP_SERVOS)
        self.pos: list[int | None] = [None] * n      # последнее заданное положение (серво без обратной связи)

        tiles = QtWidgets.QHBoxLayout()
        tiles.setSpacing(12)
        self.tiles = []
        for k, sv in enumerate(config.TABLE_CLAMP_SERVOS):
            t = Tile(f"Серво {k + 1} (M577 I{sv}), ед.", "—", "CoordValue", reserve="000")
            t.setMinimumWidth(230)
            t.setToolTip("Последнее заданное положение. «—» — с момента запуска пульта не задавалось")
            self.tiles.append(t)
            tiles.addWidget(t)
        tiles.addStretch(1)
        self.add(tiles)

        main = QtWidgets.QHBoxLayout()
        main.setSpacing(12)
        main.addWidget(button("Прижать стол", "primary", lambda: self._preset(True),
                              "main M655 1 — оба серво в «прижат» (table_clamp_close_pos)"))
        main.addWidget(button("Отпустить стол", "primary", lambda: self._preset(False),
                              "main M655 0 — оба серво в «отпущен» (table_clamp_open_pos)"))
        main.addStretch(1)
        self.add(main)

        g = QtWidgets.QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(10)
        g.addWidget(label("Серво", "Muted"), 0, 0)
        self.sel = Segmented([("Оба", BOTH)] + [(f"Серво {k + 1}", k) for k in range(n)], BOTH)
        g.addWidget(self.sel, 0, 1)
        g.addWidget(label("Шаг", "Muted"), 1, 0)
        self.step = Segmented([(f"{v} ед.", v) for v in config.TABLE_CLAMP_STEPS], 2)
        g.addWidget(self.step, 1, 1)
        g.setColumnStretch(1, 1)
        self.add(g)

        jog = QtWidgets.QHBoxLayout()
        jog.setSpacing(12)
        for text, d in (("◀  −", -1), ("+  ▶", 1)):
            b = button(text, "jog", lambda d=d: self._nudge(d),
                       "Повернуть выбранные серво на шаг (держите — повторяется)")
            b.setAutoRepeat(True)
            b.setAutoRepeatDelay(400)
            b.setAutoRepeatInterval(150)
            b.setMinimumWidth(130)
            jog.addWidget(b)
        jog.addSpacing(16)
        jog.addWidget(label("В положение", "Muted"))
        self.target = Stepper(150, config.TABLE_CLAMP_MIN, config.TABLE_CLAMP_MAX, 1, " ед.")
        jog.addWidget(self.target, 1)
        jog.addWidget(button("Задать", None, self._goto, "Выбранные серво в это положение (M577 I<n> V<ед.>)"))
        self.add(jog)

        save = QtWidgets.QHBoxLayout()
        save.setSpacing(12)
        save.addWidget(button("Запомнить как «прижат»", None, lambda: self._remember(True),
                              "Текущие положения выбранных серво → table_clamp_close_pos в settings_printer.json, "
                              "затем шлюз перечитывает настройки (main M614)"))
        save.addWidget(button("Запомнить как «отпущен»", None, lambda: self._remember(False),
                              "Текущие положения выбранных серво → table_clamp_open_pos"))
        save.addStretch(1)
        self.add(save)

    # --- выбор и состояние ---
    def _selected(self) -> list[int]:
        v = self.sel.value()
        return list(range(len(self.pos))) if v in (None, BOTH) else [v]

    def _show(self):
        for t, p in zip(self.tiles, self.pos):
            t.set("—" if p is None else str(p))

    def _send(self, k: int, value: int) -> bool:
        value = int(max(config.TABLE_CLAMP_MIN, min(config.TABLE_CLAMP_MAX, round(value))))
        if not self.ctx.link.send(Cmd.servo_set(config.TABLE_CLAMP_BOARD, config.TABLE_CLAMP_SERVOS[k], value)):
            return False
        self.pos[k] = value
        return True

    def _settings(self):
        """settings_printer.json шлюза (или None, если не открывается)."""
        try:
            m = printer_settings.SettingsModel(printer_settings.default_path(self.ctx.settings))
            m.load()
            return m
        except (OSError, ValueError):
            return None

    # --- действия ---
    def _preset(self, closed: bool):
        if not self.ctx.link.send(Cmd.TABLE_CLAMP if closed else Cmd.TABLE_RELEASE):
            return
        m = self._settings()
        key = "table_clamp_close_pos" if closed else "table_clamp_open_pos"
        for k in range(len(self.pos)):
            v = m.get(key, k) if m and m.has(key) else None
            self.pos[k] = int(v) if isinstance(v, (int, float)) else None
        self._show()

    def _nudge(self, d: int):
        step = int(self.step.value() or 1)
        for k in self._selected():
            base = self.pos[k] if self.pos[k] is not None else int(self.target.value())
            self._send(k, base + d * step)
        self._show()
        sel = self._selected()
        if len(sel) == 1 and self.pos[sel[0]] is not None:
            self.target.set_value(self.pos[sel[0]])

    def _goto(self):
        for k in self._selected():
            self._send(k, int(self.target.value()))
        self._show()

    def _remember(self, closed: bool):
        key = "table_clamp_close_pos" if closed else "table_clamp_open_pos"
        name = "«прижат»" if closed else "«отпущен»"
        sel = [k for k in self._selected() if self.pos[k] is not None]
        if not sel:
            QtWidgets.QMessageBox.warning(self, "Прижим стола", "Положение выбранных серво ещё не задавалось.")
            return
        m = self._settings()
        if m is None or not m.has(key):
            QtWidgets.QMessageBox.warning(self, "Прижим стола",
                                          f"Не удалось открыть settings_printer.json шлюза или в нём нет {key}.")
            return
        vals = ", ".join(f"серво {k + 1} = {self.pos[k]}" for k in sel)
        r = QtWidgets.QMessageBox.question(self, "Прижим стола", f"Записать положение {name}: {vals}?")
        if r != QtWidgets.QMessageBox.Yes:
            return
        try:
            for k in sel:
                m.set(key, k, int(self.pos[k]))
            m.save()
        except (OSError, IndexError, KeyError) as e:
            QtWidgets.QMessageBox.warning(self, "Прижим стола", f"Не удалось записать: {e}")
            return
        self.ctx.link.send(Cmd.LOAD_SETTINGS)


class HydraulicsCard(Card):
    """Реле насосов и клапанов (модуль реле платы 2, M579). Состав каналов — config.HYDRAULICS."""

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
            t.setToolTip(f"Плата {ch['board']}, реле {ch['pin'] + 1} (num{ch['board']} M579 I{ch['pin']} S1/S0)")
            t.setMinimumHeight(72)
            self.toggles.append(t)
            grid.addWidget(t, i // 2, i % 2)
        self.add(grid)
        self.body.addStretch(1)
        self.add(button("Выключить всё", "danger", ctx.hydro.all_off))
        ctx.hydro.changed.connect(lambda k, on: self.toggles[k].set_silent(on))


class LightCard(Card):
    """Подсветка RGB и вентиляторы платы 2."""

    def __init__(self, ctx: Ctx):
        super().__init__("Подсветка и обдув", "Лента RGB — FAN1–FAN3, вентиляторы — FAN4, FAN5 и общий ШИМ скорости")
        self.ctx = ctx
        self.setStyleSheet(f"QFrame#Card {{ border-top: 6px solid {BRAND['yellow']}; }}")
        self._color = (0, 0, 0)
        g = QtWidgets.QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(10)
        g.addWidget(label("Цвет", "Muted"), 0, 0)
        self.color = Segmented([(n, c) for n, c in config.RGB_PRESETS], (0, 0, 0))
        self.color.changed.connect(self._set_color)
        g.addWidget(self.color, 0, 1)
        g.addWidget(label("Яркость", "Muted"), 1, 0)
        self.level = Segmented([(f"{v} %", v) for v in config.LIGHT_LEVELS], 100)
        self.level.changed.connect(lambda _v: self._send_light())
        g.addWidget(self.level, 1, 1)
        g.addWidget(label("Вентиляторы", "Muted"), 2, 0)
        self.fans = ToggleButton("Вентиляторы", self._fans)
        g.addWidget(self.fans, 2, 1)
        g.addWidget(label("Скорость", "Muted"), 3, 0)
        self.speed = Segmented([(f"{v} %", v) for v in config.FAN_SPEEDS], 100)
        self.speed.changed.connect(lambda v: ctx.link.send(Cmd.fan_speed(v)))
        g.addWidget(self.speed, 3, 1)
        g.setColumnStretch(1, 1)
        self.add(g)

    def _set_color(self, c):
        self._color = c
        self._send_light()

    def _send_light(self):
        self.ctx.link.send_many(Cmd.rgb(*self._color, self.level.value() or 100))

    def _fans(self, on: bool):
        cmds = Cmd.fans(on)
        if on:
            cmds.append(Cmd.fan_speed(self.speed.value() or 100))
        self.ctx.link.send_many(cmds)


class TablePage(QtWidgets.QWidget):
    title = "Стол и гидравлика"

    def __init__(self, ctx: Ctx):
        super().__init__()
        self.ctx = ctx
        _, lay = page_layout(self)
        lay.addWidget(TablePanel(ctx))
        lay.addWidget(ClampCard(ctx))
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(20)
        row.addWidget(BedCard(ctx), 1)
        row.addWidget(HydraulicsCard(ctx), 2)
        lay.addLayout(row)
        lay.addWidget(LightCard(ctx))
        lay.addStretch(1)

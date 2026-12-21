"""Калибровка и сервис: высоты сопел лазером, базирование, подключение."""
from __future__ import annotations

import os

from PyQt5 import QtWidgets
from PyQt5.QtCore import Qt

from .. import config, printer_settings
from ..context import Ctx
from ..protocol import Cmd
from ..theme import C, head_color, styled
from ..widgets import Card, Led, ToggleButton, ValueLabel, button, label
from .components import HeadChips, page_layout


class CalibrationPage(QtWidgets.QWidget):
    title = "Калибровка и сервис"

    def __init__(self, ctx: Ctx, on_reconnect):
        super().__init__()
        self.ctx = ctx
        _, lay = page_layout(self)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(20)

        # ── высоты сопел ──
        nz = Card("Высоты сопел — лазер",
                  "Луч идёт вдоль X. Каретка подводит головку к лучу, Z опускается, пока сопло его не перекроет. "
                  "Поправка — высота сопла относительно головки 1; при печати шлюз добавляет её к Z каждой головки.")
        top = QtWidgets.QHBoxLayout()
        self.led_laser = Led("Луч лазера: нет данных")
        top.addWidget(self.led_laser, 1)
        top.addWidget(button("Обновить поправки", None, lambda: ctx.link.send(Cmd.REQUEST_OFFSETS),
                             "Запросить у шлюза текущие поправки (main M652)"))
        nz.add(top)
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(10)
        for c, t in enumerate(("Головка", "Поправка Z, мм", "Состояние", "", "")):
            grid.addWidget(label(t, "TileName"), 0, c)
        self.rows = []
        for i in range(config.N_HEADS):
            n = i + 1
            name = label(config.HEADS[i]["name"])
            styled(name, lambda k=i: f"font-weight:700; color:{head_color(k)}; font-size:20px;")
            val = ValueLabel("—", "-0.0000", "MidValue", Qt.AlignRight | Qt.AlignVCenter)
            state = ValueLabel("нет данных", "задана вручную", "Muted")
            b_cal = button("Калибровать", "primary", lambda k=n: self._calibrate(k),
                           f"Калибровка высоты сопла головки {n} лазером (main M631 {n})")
            b_set = button("✎", None, lambda k=n: self._edit(k), "Задать поправку вручную (main M651)")
            b_set.setFixedWidth(72)
            for c, w in enumerate((name, val, state, b_cal, b_set)):
                grid.addWidget(w, n, c)
            self.rows.append((val, state))
        grid.setColumnStretch(2, 1)
        nz.add(grid)
        nz.add(label("Калибровать выбранные головки по очереди:", "Muted"))
        nz.add(HeadChips(ctx, size=56, caption=False))
        br = QtWidgets.QHBoxLayout()
        br.addWidget(button("Калибровать выбранные", "go", lambda: self._calibrate(0)))
        br.addStretch(1)
        nz.add(br)
        row.addWidget(nz, 3)

        # ── базирование и настройки ──
        mech = Card("Кинематика")
        self.led_home = Led("Home выполнен")
        mech.add(self.led_home)
        mech.add(button("⌂  Home — базирование", "primary", lambda: ctx.link.send_many(Cmd.home(ctx.heads.mask)),
                        "X, Y и Z выбранных головок (невыбранные головки не двигаются)"))
        mech.add(button("⌂  Home всех осей", None, lambda: ctx.link.send_many(Cmd.HOME_ALL),
                        "Обе платы: Z всех шести головок, затем X, Y и стол — как раньше"))
        mech.add(button("Загрузить настройки в контроллер", None, lambda: ctx.link.send(Cmd.LOAD_SETTINGS),
                        "Шлюз перечитывает settings_printer.json и отправляет настройки моторов на платы"))
        mech.add(button("Настройки принтера…", None, lambda: printer_settings.open_dialog(self, ctx),
                        "Правка settings_printer.json шлюза"))
        mech.body.addStretch(1)
        row.addWidget(mech, 1)
        lay.addLayout(row)

        # ── подключение ──
        conn = Card("Подключение к контроллеру")
        g = QtWidgets.QHBoxLayout()
        g.setSpacing(16)
        self.host = QtWidgets.QLineEdit(ctx.settings.host)
        self.port = QtWidgets.QLineEdit(str(ctx.settings.port))
        self.port.setMaximumWidth(160)
        g.addWidget(label("Адрес"))
        g.addWidget(self.host, 2)
        g.addWidget(label("Порт"))
        g.addWidget(self.port)
        self.demo = ToggleButton("Демо-режим")
        self.demo.set_silent(ctx.settings.demo)
        g.addWidget(self.demo)
        g.addWidget(button("Применить и переподключить", "primary", lambda: self._apply(on_reconnect)))
        conn.add(g)
        # шлюз: путь, автозапуск
        g2 = QtWidgets.QHBoxLayout()
        g2.setSpacing(16)
        g2.addWidget(label("Шлюз"))
        self.gw_path = QtWidgets.QLineEdit(ctx.settings.gateway_path or config.DEFAULT_GATEWAY_PATH)
        g2.addWidget(self.gw_path, 1)
        g2.addWidget(button("Обзор…", None, self._browse_gw))
        self.gw_auto = ToggleButton("Запускать при старте", on_text="да", off_text="нет")
        self.gw_auto.set_silent(ctx.settings.gateway_autostart)
        g2.addWidget(self.gw_auto)
        g2.addWidget(button("Перезапустить шлюз", None, self._restart_gw,
                            "Закрыть шлюз, запущенный пультом, и запустить снова"))
        conn.add(g2)
        self.gw_msg = label("", "Muted", wrap=True)
        conn.add(self.gw_msg)
        lay.addWidget(conn)
        lay.addStretch(1)

        ctx.link.state_changed.connect(self._on_state)
        ctx.link.homed_changed.connect(lambda ok: self.led_home.set(ok))
        ctx.link.offsets_changed.connect(self._on_offsets)
        self._on_offsets(ctx.link.offsets, ctx.link.calibrated)

    def _calibrate(self, n: int):
        what = f"головки {n}" if n else f"головок {config.mask_text(self.ctx.heads.mask)}"
        if not n and not self.ctx.heads.mask:
            QtWidgets.QMessageBox.warning(self, "Калибровка", "Не выбрана ни одна головка.")
            return
        r = QtWidgets.QMessageBox.question(
            self, "Калибровка сопел",
            f"Калибровка высоты сопла {what} лазером.\n\nКаретка поедет к лучу, головки опустятся по Z. "
            f"Убедитесь, что рабочая зона свободна и шприцы зажаты.")
        if r == QtWidgets.QMessageBox.Yes:
            self.ctx.link.send(Cmd.calibrate(n))

    def _edit(self, n: int):
        cur = self.ctx.link.offsets[n - 1]
        v, ok = QtWidgets.QInputDialog.getDouble(
            self, "Поправка Z", f"Головка {n}: поправка Z относительно головки 1, мм",
            cur if cur is not None else 0.0, -20.0, 20.0, 4)
        if ok:
            self.ctx.link.send(Cmd.set_offset(n, v))
            self.ctx.link.send(Cmd.REQUEST_OFFSETS)

    def _on_offsets(self, offs, calibrated):
        for i, (val, state) in enumerate(self.rows):
            v = offs[i] if offs and len(offs) > i else None
            val.setText("—" if v is None else f"{v:+.4f}")
            if v is None:
                state.setText("нет данных")
            elif calibrated >> i & 1:
                state.setText("откалибрована ✓")
            else:
                state.setText("задана вручную")

    def _apply(self, on_reconnect):
        s = self.ctx.settings
        s.host = self.host.text().strip() or s.host
        try:
            s.port = int(self.port.text())
        except ValueError:
            self.port.setText(str(s.port))
        s.demo = self.demo.isChecked()
        self._save_gw()
        s.save()
        if s.gateway_autostart:
            self.ctx.gateway.start()
            self.gw_msg.setText(self.ctx.gateway.message)
        on_reconnect()

    def _save_gw(self):
        s = self.ctx.settings
        path = self.gw_path.text().strip()
        s.gateway_path = "" if path == config.DEFAULT_GATEWAY_PATH else path
        s.gateway_autostart = self.gw_auto.isChecked()

    def _browse_gw(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Шлюз tcp_to_udp", os.path.dirname(self.gw_path.text()), "Программа (*.exe);;Все файлы (*)")
        if path:
            self.gw_path.setText(path)
            self._save_gw()
            self.ctx.settings.save()

    def _restart_gw(self):
        self._save_gw()
        self.ctx.settings.save()
        self.ctx.gateway.restart()
        self.gw_msg.setText(self.ctx.gateway.message)

    def _on_state(self, board, st):
        if board == 1:
            beam = st.laser()
            text = {None: "Луч лазера: нет данных", True: "Луч лазера: цел", False: "Луч лазера: перекрыт"}[beam]
            self.led_laser.set(beam is True, warn=beam is False)
            if self.led_laser.lbl.text() != text:
                self.led_laser.lbl.setText(text)

"""Консоль: журнал обмена, ручная команда, расшифровка телеметрии st1 / st2, оформление."""
from __future__ import annotations

import time

from PyQt5 import QtWidgets

from .. import auth, config, printer_settings
from ..context import Ctx
from ..protocol import AXIS_NAMES, BoardState

_FLAGS = ["Моторы платы движутся", "Кольцевой буфер движется", "Идёт программа", "Пауза G4", "Ждём температуру"]


def _flag(i):
    return lambda s: "да" if (s.moving, s.moving_kinem, s.ring_buf_en, s.waiting_time, s.waiting_temp)[i] else "—"


def _opt(v, fmt="{:.2f}"):
    return "—" if v is None else fmt.format(v)


TELEMETRY_ROWS = [
    ("Принято команд (N)", lambda s: s.line_num),
    ("Кадров в буфере", lambda s: s.ring_counter),
]
TELEMETRY_ROWS += [(n, _flag(i)) for i, n in enumerate(_FLAGS)]
TELEMETRY_ROWS += [
    ("Лазеры", lambda s: s.lasers or "—"),
    ("Концевики", lambda s: "".join(map(str, s.endstops))),
    ("Стадия базирования", lambda s: s.home_stage),
    ("Стол, °C", lambda s: f"{s.bed_temp:.2f}"),
    ("Уставка стола, °C", lambda s: f"{s.bed_setpoint:.0f}"),
    ("Система координат", lambda s: s.coord_sys or "—"),
    ("Текущая СК X Y Z", lambda s: f"{s.x:.2f} {s.y:.2f} {s.z:.2f}" if s.has_xyz else "—"),
    ("Машина X Y Z", lambda s: f"{s.mx:.2f} {s.my:.2f} {s.mz:.2f}" if s.has_xyz else "—"),
    ("Головки печатают", lambda s: config.mask_text(s.mask) if s.mask >= 0 else "—"),
    ("Z головок, мм", lambda s: " ".join(_opt(v) for v in s.heads_z)),
    ("E головок, мм", lambda s: " ".join(_opt(v) for v in s.heads_e)),
    ("Стол (2 мотора), мм", lambda s: " ".join(_opt(v, "{:.1f}") for v in s.table)),
]
TELEMETRY_ROWS += [(f"Мотор {i}: шаги", lambda s, i=i: s.pos_steps[i]) for i in range(8)]
from ..widgets import Card, Segmented, ToggleButton, button, label


class ConsolePage(QtWidgets.QWidget):
    title = "Консоль"

    def __init__(self, ctx: Ctx):
        super().__init__()
        self.ctx = ctx
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 28)
        outer.setSpacing(20)

        mode = Card("Интерфейс")
        self.theme_seg = Segmented([("☀  Светлая", "light"), ("☾  Тёмная", "dark")], ctx.settings.theme)
        self.theme_seg.changed.connect(lambda t: ctx.set_theme(t))
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(16)
        row.addWidget(label("Тема", "Muted"))
        row.addWidget(self.theme_seg, 2)
        row.addSpacing(24)
        row.addWidget(button("⚙  Настройки принтера", None, self._printer_settings,
                             "Параметры моторов, калибровки сопел, подложек (settings_printer.json шлюза)"))
        row.addStretch(1)
        row.addWidget(button("🔒  Сменить пароль", None, self._change_password,
                             "Пароль входа хранится в settings.json в виде хэша"))
        mode.add(row)
        outer.addWidget(mode)

        root = QtWidgets.QHBoxLayout()
        root.setSpacing(20)
        outer.addLayout(root, 1)

        logc = Card("Журнал обмена")
        self.show_rx = ToggleButton("Телеметрия", on_text="показ.", off_text="скрыта")
        logc.add_to_header(self.show_rx)
        logc.add_to_header(button("Очистить", None, lambda: self.log.clear()))
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(3000)
        logc.add(self.log, 1)
        row = QtWidgets.QHBoxLayout()
        self.board = QtWidgets.QComboBox()
        self.board.addItems(["main", "num1", "num2", "(без префикса)"])
        self.board.setFixedWidth(220)
        self.cmd = QtWidgets.QLineEdit()
        self.cmd.setPlaceholderText("Команда, например M587 I4 H")
        self.cmd.returnPressed.connect(self._send)
        row.addWidget(self.board)
        row.addWidget(self.cmd, 1)
        row.addWidget(button("Отправить", "primary", self._send))
        logc.add(row)
        root.addWidget(logc, 3)

        self.cmd_row = row
        tc = Card("Телеметрия")
        self.tel_card = tc
        self.table = QtWidgets.QTableWidget()
        self.rows = [name for name, _ in TELEMETRY_ROWS]
        self.table.setRowCount(len(self.rows))
        self.table.setColumnCount(2)
        self.table.setHorizontalHeaderLabels(["st1", "st2"])
        self.table.setVerticalHeaderLabels(self.rows)
        self.axes_lbl = label("Моторы платы 1: " + " ".join(AXIS_NAMES[1]) + " · платы 2: " + " ".join(AXIS_NAMES[2]),
                              "Muted", wrap=True)
        tc.add(self.axes_lbl)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        tc.add(self.table, 1)
        root.addWidget(tc, 2)

        ctx.link.command_sent.connect(lambda c: self._append("→", c))
        ctx.link.raw_lines.connect(self._rx)
        ctx.link.state_changed.connect(self._state)
        ctx.link.connected_changed.connect(
            lambda ok: self._append("•", "подключено" if ok else "нет связи"))

    def _printer_settings(self):
        printer_settings.open_dialog(self, self.ctx)

    def _change_password(self):
        if auth.change(self.ctx.settings, self):
            self._append("•", "пароль входа изменён")

    def theme_synced(self, name: str):
        self.theme_seg.set_value(name)

    def _append(self, arrow: str, text: str):
        self.log.appendPlainText(f"{time.strftime('%H:%M:%S')}  {arrow}  {text}")

    def _rx(self, lines: list):
        if self.show_rx.isChecked():
            # телеметрия идёт ~2000 строк/с — показываем последние из пачки
            for ln in lines[-10:]:
                self._append("←", ln)

    def _send(self):
        t = self.cmd.text().strip()
        if not t:
            return
        b = self.board.currentText()
        self.ctx.link.send(t if b.startswith("(") else f"{b} {t}")
        self.cmd.clear()

    def _state(self, board: int, st: BoardState):
        col = board - 1
        if col not in (0, 1):
            return
        for i, (_, get) in enumerate(TELEMETRY_ROWS):
            try:
                txt = str(get(st))
            except (IndexError, ValueError):
                txt = "—"
            it = self.table.item(i, col)
            if it is None:
                self.table.setItem(i, col, QtWidgets.QTableWidgetItem(txt))
            elif it.text() != txt:
                it.setText(txt)

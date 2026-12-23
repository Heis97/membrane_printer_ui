"""Карточки и элементы, которые повторяются на нескольких экранах."""
from __future__ import annotations

from PyQt5 import QtWidgets
from PyQt5.QtCore import Qt

from .. import config, extrusion
from ..context import Ctx
from ..protocol import Cmd
from ..theme import C, head_color, styled
from ..widgets import Card, ElidedLabel, HoldButton, Segmented, Stepper, Tile, ToggleButton, button, label


def home_commands(ctx: Ctx, all_axes: bool = False) -> list[str]:
    """Home со скоростью Z из настроек пульта (home_speed, мм/с).

    Пока идёт Home, плата разгоняет каждый мотор до его скорости V (v_def из settings_printer.json),
    поэтому перед Home моторам Z базируемых головок ставится V = home_speed, а когда базирование платы
    закончится (или по «Стоп»), пульт возвращает им v_def. Делитель M589 X — под ту же скорость.
    all_axes — все Z обеих плат, X, Y и стол; иначе X, Y и Z выбранных головок."""
    from .. import printer_settings
    gw = printer_settings.gateway_json(ctx.settings)
    v = float(ctx.settings.home_speed)
    pre, restore = [], {}
    for k, h in enumerate(config.HEADS):
        if not all_axes and not ctx.heads.selected(k + 1):
            continue
        b, zm = int(h["board"][-1]), int(h["z"])
        try:
            v_def = float(gw.get(f"v_def{b}", [])[zm])
        except (IndexError, TypeError, ValueError):
            v_def = 10.5
        pre.append(f"{h['board']} M587 I{zm} V{v:.3f}")
        restore.setdefault(b, []).append(f"{h['board']} M587 I{zm} V{v_def:.3f}")
    z_steps = printer_settings.steps_per_mm(ctx.settings, 1, int(config.HEADS[3]["z"]), 400.0)
    div = Cmd.home_divider(v, z_steps)
    home = Cmd.home_all(div) if all_axes else Cmd.home(ctx.heads.mask, div)
    boards = {int(c.split()[0][-1]) for c in home}
    ctx.link.home_speed_restore({b: cmds for b, cmds in restore.items() if b in boards})
    return pre + home


def page_scroll(inner: QtWidgets.QWidget) -> QtWidgets.QScrollArea:
    sa = QtWidgets.QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QtWidgets.QFrame.NoFrame)
    sa.setWidget(inner)
    return sa


def page_layout(page: QtWidgets.QWidget) -> tuple[QtWidgets.QWidget, QtWidgets.QVBoxLayout]:
    outer = QtWidgets.QVBoxLayout(page)
    outer.setContentsMargins(0, 0, 0, 0)
    inner = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(inner)
    lay.setContentsMargins(28, 22, 28, 22)
    lay.setSpacing(18)
    outer.addWidget(page_scroll(inner))
    return inner, lay


def _chip_css(n: int, on: bool, size: int) -> str:
    """Размер — в самом стиле: min-height из общей темы иначе перебивает setFixedSize."""
    col = head_color(n - 1)
    inner = size - 4                                   # минус рамка 2 px
    fit = (f"min-width:{inner}px; max-width:{inner}px; min-height:{inner}px; max-height:{inner}px;"
           f" padding:0; border-radius:14px; font-size:22px; font-weight:800;")
    if on:
        return f"QPushButton {{ background:{col}; color:#FFFFFF; border:2px solid {col}; {fit} }}"
    return f"QPushButton {{ background:{C['surface']}; color:{col}; border:2px solid {col}; {fit} }}"


class HeadChips(QtWidgets.QWidget):
    """Шесть цветных кнопок «какие головки печатают» (маска M650). Состояние общее для всех экранов."""

    def __init__(self, ctx: Ctx, size: int = 72, caption: bool = True):
        super().__init__()
        self.ctx, self._chip_size = ctx, size
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.btns = []
        for n in range(1, config.N_HEADS + 1):
            b = QtWidgets.QPushButton(str(n))
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedSize(size, size)
            b.setToolTip(f"Головка {n}: печатает / не печатает")
            b.toggled.connect(lambda on, k=n: self._toggled(k, on))
            self.btns.append(b)
            lay.addWidget(b)
        if caption:
            self.cap = label("", "Muted")
            lay.addSpacing(8)
            lay.addWidget(self.cap)
        else:
            self.cap = None
        lay.addStretch(1)
        ctx.heads.mask_changed.connect(self._sync)
        self._sync()

    def _toggled(self, n: int, on: bool):
        if not self.ctx.heads.toggle(n, on):
            self._sync()                                 # отказ (идёт печать) — вернуть как было

    def _sync(self, *_):
        m = self.ctx.heads.mask
        for i, b in enumerate(self.btns):
            on = bool(m >> i & 1)
            b.blockSignals(True)
            b.setChecked(on)
            b.blockSignals(False)
            b.setStyleSheet(_chip_css(i + 1, on, self._chip_size))
        if self.cap is not None:
            k = len(config.heads_of(m))
            self.cap.setText("не выбрано ни одной" if not k else
                             f"печатают одновременно: {config.mask_text(m)}")

    def theme_changed(self):
        self._sync()


class HeadCard(Card):
    """Печатающая головка: выбор для печати, зажим шприца, Z / E, поправка калибровки.

    compact — без выбора материала и шприца; extrude / z_jog — кнопки поршня и Z этой головки.
    """

    def __init__(self, ctx: Ctx, n: int, compact: bool = False, extrude: bool = False, z_jog: bool = False):
        super().__init__(config.HEADS[n - 1]["name"])
        self.ctx, self.n = ctx, n
        col = head_color(n - 1)
        self.setStyleSheet(f"QFrame#Card {{ border-top: 6px solid {col}; }}")
        hs = ctx.settings.heads[n - 1]

        self.sel = QtWidgets.QPushButton()
        self.sel.setCheckable(True)
        self.sel.setFocusPolicy(Qt.NoFocus)
        self.sel.setFixedHeight(46)
        self.sel.toggled.connect(lambda on: ctx.heads.toggle(n, on) or self._sync_sel())
        self.add_to_header(self.sel)

        tiles = QtWidgets.QHBoxLayout()
        tiles.setSpacing(14)
        self.t_z = Tile("Z, мм", "—", reserve="-000.00")
        self.t_e = Tile("E, мм", "—", reserve="-000.00")
        self.t_off = Tile("Поправка Z", "—", reserve="-0.000")
        for t in (self.t_z, self.t_e, self.t_off):
            tiles.addWidget(t)
        self.add(tiles)

        self.summary = None
        if not compact:
            form = QtWidgets.QGridLayout()
            form.setHorizontalSpacing(14)
            form.setVerticalSpacing(10)
            form.addWidget(label("Материал", "Muted"), 0, 0)
            cb = QtWidgets.QComboBox()
            cb.setEditable(True)
            cb.addItems(config.MATERIALS)
            cb.setCurrentText(hs.material)
            cb.currentTextChanged.connect(self._set_material)
            form.addWidget(cb, 0, 1)
            form.addWidget(label("Шприц", "Muted"), 1, 0)
            syr = Segmented([(f"{v} мл", v) for v in config.SYRINGE_VOLUMES], hs.syringe_ml)
            syr.changed.connect(self._set_syringe)
            form.addWidget(syr, 1, 1)
            form.setColumnStretch(1, 1)
            self.add(form)
        else:
            self.summary = ElidedLabel("", "Muted")
            self.add(self.summary)
            self._summary()

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(10)
        self.clamp = ToggleButton("Зажим шприца", lambda on: ctx.heads.set_clamp(n, on))
        self.clamp.setToolTip("Сервопривод зажима: нажата — шприц зажат")
        row.addWidget(self.clamp, 1)
        grip = button("Захватить", None, lambda: ctx.link.send(Cmd.grip(n)),
                      "Каретка поршня едет до концевика штока, затем серво зажимает шприц (main M624). "
                      "Шприца нет — каретка остановится на нижнем концевике без захвата")
        row.addWidget(grip)
        self.add(row)
        if z_jog:
            # Z этой головки — отдельной строкой: в одной строке с зажимом карточка шире трети
            # экрана Full HD, и три головки в ряд не помещались
            zr = QtWidgets.QHBoxLayout()
            zr.setSpacing(10)
            self.z_up = HoldButton("▲ Z", lambda s: self._z(s, 1))
            self.z_dn = HoldButton("▼ Z", lambda s: self._z(s, -1))
            for b in (self.z_up, self.z_dn):
                b.setToolTip("Z только этой головки")
                zr.addWidget(b, 1)
            self.add(zr)
        if extrude:
            er = QtWidgets.QHBoxLayout()
            er.setSpacing(10)
            er.addWidget(HoldButton("▼  Выдавить", lambda s: self._extrude(s, 1)))
            er.addWidget(HoldButton("▲  Втянуть", lambda s: self._extrude(s, -1)))
            self.add(er)

        ctx.heads.mask_changed.connect(self._sync_sel)
        ctx.heads.clamp_changed.connect(lambda k, on: k == n and self.clamp.set_silent(on))
        ctx.link.state_changed.connect(self._on_state)
        ctx.link.offsets_changed.connect(self._on_offsets)
        self._sync_sel()
        self._on_offsets(ctx.link.offsets, ctx.link.calibrated)

    def _sel_css(self) -> str:
        col = head_color(self.n - 1)
        if self.sel.isChecked():
            return (f"QPushButton {{ background:{col}; color:#FFFFFF; border:none; border-radius:12px;"
                    f" min-height:46px; font-size:16px; padding:0 14px; }}")
        return (f"QPushButton {{ background:{C['surface2']}; color:{C['muted']}; border:1px solid {C['border']};"
                f" border-radius:12px; min-height:46px; font-size:16px; padding:0 14px; }}")

    def _sync_sel(self, *_):
        on = self.ctx.heads.selected(self.n)
        self.sel.blockSignals(True)
        self.sel.setChecked(on)
        self.sel.blockSignals(False)
        self.sel.setText("✓ печатает" if on else "не печатает")
        self.sel.setStyleSheet(self._sel_css())

    def theme_changed(self):
        self._sync_sel()

    def _on_state(self, board, st):
        if board != (1 if self.n <= 3 else 2):
            return
        z, e = self.ctx.link.head_z(self.n), self.ctx.link.head_e(self.n)
        self.t_z.set("—" if z is None else f"{z:.2f}")
        self.t_e.set("—" if e is None else f"{e:.2f}")

    def _on_offsets(self, offs, calibrated):
        v = offs[self.n - 1] if offs and len(offs) >= self.n else None
        if v is None:
            self.t_off.set("—")
        else:
            mark = "" if calibrated >> (self.n - 1) & 1 else " *"
            self.t_off.set(f"{v:+.3f}{mark}")
        self.t_off.setToolTip("* — задана вручную или не калибровалась в этом сеансе шлюза")

    def _summary(self):
        hs = self.ctx.settings.heads[self.n - 1]
        self.summary.set_text(f"{hs.material} · шприц {hs.syringe_ml} мл")

    def showEvent(self, e):
        if self.summary is not None:
            self._summary()
        super().showEvent(e)

    def _z(self, pressed: bool, direction: int):
        if pressed:
            self.ctx.link.send_many(Cmd.head_z(self.n, direction * config.Z_TRAVEL_HOLD, config.Z_SPEED_DEFAULT))
        else:
            self.ctx.link.send(Cmd.head_z_stop(self.n))

    def _extrude(self, pressed: bool, direction: int):
        s = self.ctx.settings
        ml = s.heads[self.n - 1].syringe_ml
        if pressed:
            v = extrusion.speed_mm_s(s.extrude_rate, ml)
            self.ctx.link.send_many(Cmd.head_e(self.n, direction * 100000.0, v))
        else:
            self.ctx.link.send(Cmd.head_e_stop(self.n))

    def _set_syringe(self, v):
        self.ctx.settings.heads[self.n - 1].syringe_ml = int(v)
        self.ctx.settings.save()

    def _set_material(self, t: str):
        self.ctx.settings.heads[self.n - 1].material = t
        self.ctx.settings.save()


class BedCard(Card):
    """Термостол (только нагрев): текущая и установленная температура."""

    def __init__(self, ctx: Ctx, title: str = "Термостол"):
        super().__init__(title)
        self.ctx = ctx
        top = QtWidgets.QHBoxLayout()
        top.setSpacing(20)
        self.cur = Tile("Сейчас", "— °C", "BigValue", reserve="00.0 °C")
        top.addWidget(self.cur)
        col = QtWidgets.QVBoxLayout()
        col.setSpacing(4)
        col.addWidget(label("Установка", "TileName"))
        self.step = Stepper(ctx.bed.setpoint, config.BED_TEMP_MIN, config.BED_TEMP_MAX, 1, " °C")
        self.step.valueChanged.connect(ctx.bed.set_setpoint)
        self.step.setMaximumWidth(380)
        col.addWidget(self.step)
        top.addLayout(col, 1)
        self.add(top)
        self.toggle = ToggleButton("Нагрев", ctx.bed.set_on)
        self.add(self.toggle)
        self.body.addStretch(1)
        ctx.bed.changed.connect(self._sync)
        ctx.link.state_changed.connect(self._on_state)
        self._sync()

    def _sync(self):
        self.step.set_value(self.ctx.bed.setpoint)
        self.toggle.set_silent(self.ctx.bed.on)

    def _on_state(self, board, st):
        if board == config.BED_BOARD:
            self.cur.set(f"{self.ctx.link.bed_temp():.1f} °C")


def _ask(parent, title: str, text: str, ok_text: str | None, icon=None) -> bool:
    box = QtWidgets.QMessageBox(parent)
    box.setIcon(icon or QtWidgets.QMessageBox.Warning)
    box.setWindowTitle(title)
    box.setText(text)
    ok = box.addButton(ok_text, QtWidgets.QMessageBox.AcceptRole) if ok_text else None
    box.addButton("Отмена" if ok_text else "Понятно", QtWidgets.QMessageBox.RejectRole)
    box.exec_()
    return ok is not None and box.clickedButton() is ok


def start_with_checks(parent: QtWidgets.QWidget, ctx: Ctx) -> None:
    """Старт печати с проверками: связь, выбраны головки, зажаты шприцы, откалиброваны сопла."""
    job = ctx.job
    if job.active or not job.program:
        return
    if not ctx.link.connected:
        QtWidgets.QMessageBox.warning(parent, "Нет связи", "Нет связи с контроллером принтера.")
        return
    p = job.program
    mask = ctx.heads.mask
    if not mask and not p.sets_mask:
        _ask(parent, "Головки", "Не выбрана ни одна головка для печати.", None, QtWidgets.QMessageBox.Critical)
        return
    heads = config.heads_of(mask | p.used_mask)
    warn = []
    loose = [n for n in heads if not ctx.heads.clamped[n - 1]]
    if loose:
        warn.append(f"Шприцы не зажаты (по данным пульта): головки {', '.join(map(str, loose))}.")
    if ctx.settings.autocalibration:
        offs = ctx.link.offsets
        nocal = [n for n in heads if offs[n - 1] is None]
        if nocal:
            warn.append(f"Шлюз не прислал поправки Z для головок {', '.join(map(str, nocal))} — "
                        f"их высота может не совпадать. Откалибруйте лазером («Калибровка»).")
    if not ctx.link.homed:
        warn.append("Базирование (Home) в этом сеансе не выполнялось.")
    if warn and not _ask(parent, "Перед печатью", "\n\n".join(warn), "Печатать всё равно"):
        return
    job.start()

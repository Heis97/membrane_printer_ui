"""Общий контекст экранов: связь, задание, общие модели состояния."""
from __future__ import annotations

from PyQt5 import QtCore

from . import config
from .gateway import GatewayProcess
from .job import Job
from .printer import PrinterLink
from .protocol import Cmd


class BedModel(QtCore.QObject):
    """Термостол (только нагрев) — одно состояние для всех экранов. Marlin: M140 S<°C>, S0 — выкл."""

    changed = QtCore.pyqtSignal()

    def __init__(self, link: PrinterLink, settings: config.UserSettings):
        super().__init__()
        self.link, self.settings = link, settings
        self.on = False
        self.setpoint = int(settings.bed_setpoint)

    def set_on(self, on: bool):
        if on != self.on:
            self.on = on
            self.link.send(Cmd.bed_temp(self.setpoint if on else 0))
            self.changed.emit()

    def force_off(self):
        self.link.send(Cmd.bed_temp(0))
        if self.on:
            self.on = False
            self.changed.emit()

    def set_setpoint(self, t: float):
        t = int(round(t))
        if t != self.setpoint:
            self.setpoint = t
            self.settings.bed_setpoint = t
            self.settings.save()
            if self.on:
                self.link.send(Cmd.bed_temp(t))
            self.changed.emit()


class HeadsModel(QtCore.QObject):
    """Выбор головок для печати (M650) и зажимы шприцев — одно состояние для всех экранов."""

    mask_changed = QtCore.pyqtSignal(int)
    clamp_changed = QtCore.pyqtSignal(int, bool)        # головка 1..6, зажат

    def __init__(self, link: PrinterLink, settings: config.UserSettings):
        super().__init__()
        self.link, self.settings = link, settings
        self.clamped = [False] * config.N_HEADS

    @property
    def mask(self) -> int:
        return self.settings.print_mask

    def selected(self, n: int) -> bool:
        return bool(self.mask >> (n - 1) & 1)

    def set_mask(self, mask: int) -> bool:
        mask &= (1 << config.N_HEADS) - 1
        if mask == self.mask:
            return True
        if not self.link.send(Cmd.print_mask(mask)):
            return False                              # идёт печать
        self.settings.print_mask = mask
        self.settings.save()
        self.mask_changed.emit(mask)
        return True

    def toggle(self, n: int, on: bool) -> bool:
        bit = 1 << (n - 1)
        return self.set_mask(self.mask | bit if on else self.mask & ~bit)

    def set_clamp(self, n: int, closed: bool):
        if self.link.send(Cmd.clamp(n, closed)):
            self.clamped[n - 1] = closed
            self.clamp_changed.emit(n, closed)


class HydraulicsModel(QtCore.QObject):
    """Реле насосов и клапанов: пульт помнит, что включал (обратной связи от реле нет)."""

    changed = QtCore.pyqtSignal(int, bool)

    def __init__(self, link: PrinterLink):
        super().__init__()
        self.link = link
        self.on = [False] * len(config.HYDRAULICS)

    def set(self, i: int, on: bool):
        if self.link.send(Cmd.relay(config.HYDRAULICS[i], on)):
            self.on[i] = on
            self.changed.emit(i, on)

    def all_off(self):
        for i in range(len(self.on)):
            self.link.send(Cmd.relay(config.HYDRAULICS[i], False))
            if self.on[i]:
                self.on[i] = False
                self.changed.emit(i, False)


class Ctx:
    def __init__(self, settings: config.UserSettings):
        self.settings = settings
        self.link = PrinterLink(settings)
        self.job = Job(self.link)
        self.bed = BedModel(self.link, settings)
        self.heads = HeadsModel(self.link, settings)
        self.hydro = HydraulicsModel(self.link)
        self.gateway = GatewayProcess(settings)
        self.link.motion_lock = lambda: self.job.active
        self.heads.mask_changed.connect(lambda _m: self.job.reparse())
        self.navigate = lambda name: None      # подставляет главное окно
        self.set_theme = lambda name: None     # подставляет главное окно

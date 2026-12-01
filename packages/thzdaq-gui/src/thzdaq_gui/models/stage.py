"""A translation stage as its dock works with it: where it is, where it was
sent, whether it moves; moved, stepped, jogged, stopped and zeroed through the
lab (a DeviceModel of its own, so its polls leave the dock's others alone).

A move returns as soon as the stage has started, so the stage is read while it
moves: after a command the model follows it (a poll of where it is and whether
it moves) until it reads still, unless the person monitors it all the time, at
an interval of their own. A step goes from where the stage was sent last (the
target of a move, by anyone), else from where it was read: steps add up
exactly, whatever a reading in between rounds. A stop, a jog, a zero, or a move
that ended short of its target (at an end switch) leave it somewhere no one
sent it: the next step goes from where it is read.
"""

from typing import Optional

from PySide6.QtCore import QObject, Signal
from thzdaq_api.devices import DeviceInfo

from thzdaq_gui.device_keys import DIRECTION, JOG, MOVING, POSITION, STOP, ZERO
from thzdaq_gui.models.device import DeviceModel

KEYS = (POSITION, MOVING)  # what a poll of the stage reads
FOLLOW = 0.2  # s between the reads that follow a move
# m: still this far from its target, a move ended short of it (a microstep
# and the rounding of a reading are far less)
ARRIVED = 1e-7


class StageModel(QObject):
    changed = Signal()  # position, moving, target, jogging or problem
    monitoring_changed = Signal(bool)
    conflict = Signal(str, object)  # why, a retry that goes on anyway

    def __init__(self, session, info: DeviceInfo, parent=None):
        super().__init__(parent)
        self.device = DeviceModel(session, info, self)
        self.position: Optional[float] = None  # m, read last
        self.moving: Optional[bool] = None  # None: not read yet
        self.target: Optional[float] = None  # m, where it was sent last
        self.sending = 0  # moves this dock asked for and the lab has not answered
        self.jogging = 0  # the direction of a jog asked for, 0: none
        self.problem = ""  # why the last call failed, until one succeeds
        self.monitoring = False
        self.interval = FOLLOW  # s, of the monitor
        self.following = False  # a poll until it reads still
        device = self.device
        device.values.connect(self._read)
        device.observed.connect(self._observed)
        device.read_failed.connect(self._read_failed)
        device.set_done.connect(self._set)
        device.set_failed.connect(self._set_failed)
        device.acted.connect(self._acted)
        device.action_failed.connect(self._action_failed)
        device.conflict.connect(self.conflict)

    # What it is
    def base(self) -> Optional[float]:
        """Where a step goes from: where it was sent, else where it was read."""
        return self.target if self.target is not None else self.position

    # Commands
    def read(self) -> None:
        self.device.read(KEYS)

    def go(self, position: float) -> None:
        """Send it to a position (the guard checks the limits): a step asked
        before the lab answers goes on from there."""
        self.target = position
        self.sending += 1
        self.device.set(POSITION, position)
        self.changed.emit()

    def step(self, sign: int, distance: float) -> None:
        base = self.base()
        if base is not None:
            self.go(base + sign * abs(distance))

    def jog(self, direction: int) -> None:
        """Move on until release() or stop()."""
        self.jogging = direction
        self.target = None
        self.device.call(JOG, {DIRECTION: direction})
        self.changed.emit()

    def release(self) -> None:
        """The end of a jog: it stops; nothing when it does not jog."""
        if self.jogging:
            self.stop()

    def stop(self) -> None:
        self.jogging = 0
        self.target = None
        self.device.call(STOP)
        self.changed.emit()

    def zero(self) -> None:
        self.device.call(ZERO)

    def monitor(self, on: bool, interval: Optional[float] = None) -> None:
        """Read it every interval all the time, or only while it moves."""
        if interval is not None:
            self.interval = interval
        self.monitoring = on
        self.following = False
        if on:
            self.device.poll(self.interval, KEYS)
        else:
            self.device.stop_polling()
            if self.moving or self.jogging:
                self._follow()
        self.monitoring_changed.emit(on)

    def set_interval(self, interval: float) -> None:
        self.interval = interval
        if self.monitoring:
            self.device.poll(interval, KEYS)

    def close(self) -> None:
        """The dock goes: a jog stops, polls end."""
        self.release()
        self.following = False
        self.device.stop_polling()

    # What the lab tells
    def _follow(self) -> None:
        if not self.monitoring and not self.following:
            self.following = True
            self.device.poll(FOLLOW, KEYS)

    def _read(self, values) -> None:
        if POSITION in values:
            self.position = values[POSITION]
        if MOVING in values:
            self.moving = values[MOVING]
        if self.moving is False and not self.jogging:
            if self.following:
                self.following = False
                self.device.stop_polling()
            if self._short():
                self.target = None
        self.changed.emit()

    def _short(self) -> bool:
        """Read still away from where it was sent, with no move of this dock
        on its way: the move ended short (an end switch)."""
        return (
            self.sending == 0
            and self.target is not None
            and self.position is not None
            and abs(self.position - self.target) > ARRIVED
        )

    def _observed(self, values) -> None:
        """Sent somewhere by anyone (this dock too): where steps go from."""
        if values.get(POSITION) is not None:
            self.target = values[POSITION]
            self.changed.emit()

    def _set(self, key: str, value) -> None:
        if key == POSITION:
            self.sending -= 1
            self.target = value
            self.problem = ""
            self._follow()
            self.changed.emit()

    def _set_failed(self, key: str, value, why: str) -> None:
        if key == POSITION:
            self.sending -= 1
            self.target = None  # not sent: steps go from where it is read
        self._failed(why)

    def _acted(self, key: str, result) -> None:
        self.problem = ""
        if key == ZERO:
            self.target = None
            self.read()
        elif key in (JOG, STOP):
            self._follow()
        self.changed.emit()

    def _action_failed(self, key: str, why: str) -> None:
        if key == JOG:
            self.jogging = 0
        self._failed(why)

    def _read_failed(self, why: str) -> None:
        self.following = False
        if self.monitoring:
            self.monitoring = False
            self.device.stop_polling()
            self.monitoring_changed.emit(False)
        self._failed(why)

    def _failed(self, why: str) -> None:
        self.problem = why
        self.changed.emit()

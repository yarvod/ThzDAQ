"""A translation stage in its dock: where it is, large; send it to a position,
step it either way, jog it while a button is held, stop it, set its zero; how
fast it moves. A view over StageModel: every call goes through the lab.

The readout follows the stage while it moves; Monitor reads it all the time.
With the readout focused, ← and → step; Escape anywhere in the group stops.
"""

import math
from typing import Callable, Dict, Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from thzdaq_api.devices import ActionInfo, DeviceDescription, DeviceInfo, QuantityInfo

from thzdaq_gui import theme
from thzdaq_gui.device_keys import (
    ACCELERATION,
    JOG,
    MOVING,
    POSITION,
    SPEED,
    STOP,
    ZERO,
)
from thzdaq_gui.fields import QuantityField
from thzdaq_gui.forms import CompactDoubleSpinBox
from thzdaq_gui.models.stage import FOLLOW, StageModel
from thzdaq_gui.settings import setpoint_key, settings

# What the group shows of a stage: the dock's other panels leave them out
OWNED = (POSITION, MOVING, SPEED, ACCELERATION)
ACTIONS = (STOP, ZERO, JOG)
STEP = "step"  # the step field, remembered per stage as a setpoint is
DEFAULT_STEP = 1e-5  # m
RESOLUTION = 1e-7  # m: the readout shows a tenth of a micrometre
Share = Callable[[str, object], None]  # asks whether to change it anyway


def is_stage(described: DeviceDescription) -> bool:
    """A device this group shows: one that jogs (a LinearStage)."""
    return any(action.key == JOG for action in described.actions)


class Readout(QLabel):
    """Where the stage is, large; ← and → step it while it has the focus."""

    stepped = Signal(int)  # -1 or +1

    def __init__(self, parent=None):
        super().__init__("--", parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setStyleSheet(
            f"QLabel {{ color: {theme.ACCENT}; font-size: 22pt; font-weight: bold; }}"
            f"QLabel:focus {{ border-bottom: 2px solid {theme.ACCENT}; }}"
        )
        self.setToolTip("Where the stage is. Click, then ← and → step it")

    def keyPressEvent(self, event) -> None:
        keys = {Qt.Key_Left: -1, Qt.Key_Right: 1}
        if event.key() in keys:
            self.stepped.emit(keys[event.key()])
            return
        super().keyPressEvent(event)


ARROW_WIDTH = 48  # px: the buttons that move it are hit without aiming
ARROW_ICON = QSize(20, 20)


def arrow_button(name: str, tip: str) -> QPushButton:
    button = QPushButton(theme.icon(name), "")
    button.setToolTip(tip)
    button.setMinimumWidth(ARROW_WIDTH)
    button.setIconSize(ARROW_ICON)
    return button


def hold_button(name: str, tip: str, direction: int, model: StageModel) -> QPushButton:
    """Jogs while pressed, stops as it is released."""
    button = arrow_button(name, tip)
    button.pressed.connect(lambda: model.jog(direction))
    button.released.connect(model.release)
    return button


class StageGroup(QGroupBox):
    def __init__(
        self,
        session,
        info: DeviceInfo,
        described: DeviceDescription,
        motion: Optional[QWidget],
        share: Share,
        parent=None,
    ):
        """motion: how it moves (its speed and acceleration, kept in the
        profile), shown under the controls."""
        super().__init__("Stage", parent)
        self.ref = info.ref
        self.model = StageModel(session, info, self)
        self.model.conflict.connect(share)
        actions: Dict[str, ActionInfo] = {a.key: a for a in described.actions}
        self.actions = actions
        position = next(q for q in described.quantities if q.key == POSITION)
        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        self.readout = Readout()
        self.readout.stepped.connect(self.step)
        top.addWidget(self.readout, 1)
        self.state = QLabel()
        self.state.setWordWrap(True)
        top.addWidget(self.state)
        layout.addLayout(top)

        watch = QHBoxLayout()
        self.monitor = QCheckBox("Monitor")
        self.monitor.setToolTip("Read where it is all the time, not only as it moves")
        self.interval = CompactDoubleSpinBox()
        self.interval.setRange(0.05, 60)
        self.interval.setValue(FOLLOW)
        self.interval.setSuffix(" s")
        self.btnRead = QPushButton(theme.icon("refresh"), "Read")
        watch.addWidget(self.monitor)
        watch.addWidget(self.interval)
        watch.addWidget(self.btnRead)
        watch.addStretch()
        layout.addLayout(watch)

        grid = QGridLayout()
        self.go_to = QuantityField(position, self.ref, info.kind)
        self.go_to.set_value(settings().value(setpoint_key(self.ref, POSITION)) or 0.0)
        self.btnGo = QPushButton(theme.icon("crosshairs-gps"), "Go")
        self.btnGo.setToolTip("Send it there (or press Enter in the field)")
        grid.addWidget(QLabel("Go to"), 0, 0)
        grid.addWidget(self.go_to, 0, 1)
        grid.addWidget(self.btnGo, 0, 2)
        step = QuantityInfo(
            STEP, "Step", position.unit, minimum=0, prefixes=position.prefixes
        )
        self.step_size = QuantityField(step, self.ref, info.kind)
        remembered = settings().value(setpoint_key(self.ref, STEP))
        self.step_size.set_value(float(remembered or DEFAULT_STEP))
        # Moved by hand as on a jog pad: held « » run it, ‹ › step it by the
        # step between them
        self.btnBack = arrow_button("chevron-left", "One step back (←)")
        self.btnForward = arrow_button("chevron-right", "One step forward (→)")
        jog = actions[JOG]
        self.btnJogBack = hold_button(
            "chevron-double-left", f"{jog.title} back while held", -1, self.model
        )
        self.btnJogForward = hold_button(
            "chevron-double-right", f"{jog.title} forward while held", 1, self.model
        )
        pad = QHBoxLayout()
        pad.addWidget(self.btnJogBack)
        pad.addWidget(self.btnBack)
        pad.addWidget(self.step_size)
        pad.addWidget(self.btnForward)
        pad.addWidget(self.btnJogForward)
        grid.addWidget(QLabel("Step"), 1, 0)
        grid.addLayout(pad, 1, 1, 1, 2)
        grid.setColumnStretch(3, 1)
        layout.addLayout(grid)

        buttons = QHBoxLayout()
        stop, zero = actions[STOP], actions[ZERO]
        self.btnStop = QPushButton(theme.icon("stop", theme.BAD), stop.title)
        self.btnStop.setToolTip(f"{stop.help} (Escape)")
        self.btnStop.setStyleSheet(
            f"QPushButton {{ color: {theme.BAD}; font-weight: bold; }}"
        )
        self.btnZero = QPushButton(theme.icon("target"), zero.title)
        self.btnZero.setToolTip(zero.help)
        buttons.addWidget(self.btnStop)
        buttons.addWidget(self.btnZero)
        buttons.addStretch()
        layout.addLayout(buttons)

        if motion is not None:
            layout.addWidget(motion)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.problem.setStyleSheet(f"color: {theme.BAD}")
        self.problem.hide()
        layout.addWidget(self.problem)

        self.monitor.toggled.connect(
            lambda on: self.model.monitor(on, self.interval.value())
        )
        self.interval.valueChanged.connect(self.model.set_interval)
        self.btnRead.clicked.connect(self.model.read)
        self.btnGo.clicked.connect(self.go)
        self.go_to.apply_requested.connect(self.go)
        self.btnBack.clicked.connect(lambda: self.step(-1))
        self.btnForward.clicked.connect(lambda: self.step(1))
        self.btnStop.clicked.connect(self.model.stop)
        self.btnZero.clicked.connect(self.zero)
        stopping = QShortcut(QKeySequence(Qt.Key_Escape), self)
        stopping.setContext(Qt.WidgetWithChildrenShortcut)
        stopping.activated.connect(self.model.stop)
        self.go_to.prefix.currentIndexChanged.connect(self.refresh)
        self.model.changed.connect(self.refresh)
        self.model.monitoring_changed.connect(self.show_monitoring)
        self.refresh()
        self.model.read()

    # Commands
    def go(self) -> None:
        value = self.go_to.value()
        settings().setValue(setpoint_key(self.ref, POSITION), value)
        self.go_to.set_pending(False)
        self.model.go(value)

    def step(self, sign: int) -> None:
        distance = self.step_size.value()
        settings().setValue(setpoint_key(self.ref, STEP), distance)
        self.step_size.set_pending(False)
        self.model.step(sign, distance)

    def zero(self) -> None:
        action = self.actions[ZERO]
        answer = QMessageBox.question(self, action.title, f"{action.help}?")
        if answer == QMessageBox.Yes:
            self.model.zero()

    def stop(self) -> None:
        """The dock goes: a jog stops, its polls end."""
        self.model.close()

    def hideEvent(self, event) -> None:
        self.model.release()  # a held button never sees its release then
        super().hideEvent(event)

    # What it shows
    def shown(self, value: Optional[float]) -> str:
        """A position in the unit of the Go to field, to a tenth of a µm."""
        if value is None:
            return "--"
        factor, symbol = self.go_to.prefix.factor(), self.go_to.prefix.symbol()
        decimals = max(0, round(math.log10(factor / RESOLUTION)))
        return f"{value / factor:.{decimals}f} {symbol}"

    def refresh(self) -> None:
        model = self.model
        self.readout.setText(self.shown(model.position))
        if model.problem:
            state, color = "Error", theme.BAD
        elif model.jogging:
            state, color = (
                "Jogging " + ("→" if model.jogging > 0 else "←"),
                theme.ACCENT,
            )
        elif model.moving:
            target = model.target
            state = "Moving" + ("" if target is None else f" → {self.shown(target)}")
            color = theme.ACCENT
        elif model.moving is None:
            state, color = "Not read yet", theme.MUTED
        else:
            state, color = "Idle", theme.GOOD
        self.state.setText(state)
        self.state.setStyleSheet(
            f"QLabel {{ color: {color}; border: 1px solid {color};"
            " border-radius: 9px; padding: 2px 10px; }"
        )
        self.problem.setText(model.problem)
        self.problem.setVisible(bool(model.problem))
        known = model.base() is not None
        self.btnBack.setEnabled(known)
        self.btnForward.setEnabled(known)

    def show_monitoring(self, on: bool) -> None:
        self.monitor.blockSignals(True)
        self.monitor.setChecked(on)
        self.monitor.blockSignals(False)

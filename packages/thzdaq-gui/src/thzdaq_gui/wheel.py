"""Mouse wheel changes a spin box or combo box only after it was clicked (focused).

Without this, scrolling a dock over a setpoint field silently changes the
value. The application's style puts every field it polishes (Qt and
pyqtgraph spin boxes, combo boxes) under the guard, an event filter of the
field's own: the program's other events never go through Python. Unfocused,
the field's wheel scrolls the dock instead.
"""

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QProxyStyle,
)

GUARDED = (QAbstractSpinBox, QComboBox)


class WheelGuard(QObject):
    """The filter of a field: a wheel turn while it has no focus goes to the
    scroll area around it."""

    def eventFilter(self, obj, event) -> bool:
        if event.type() != QEvent.Wheel or obj.hasFocus():
            return False
        parent = obj.parentWidget()
        while parent is not None and not isinstance(parent, QAbstractScrollArea):
            parent = parent.parentWidget()
        if parent is not None:
            QApplication.sendEvent(parent.viewport(), event)
        return True


class GuardingStyle(QProxyStyle):
    """A style (by its name) that guards the fields it polishes: Qt polishes
    every widget once, as it is first shown (a style sheet's style asks its
    base style too)."""

    def __init__(self, name: str):
        super().__init__(name)
        self.guard = WheelGuard(self)

    def polish(self, *given):  # a widget, a palette or the application
        target = given[0]
        if isinstance(target, GUARDED):
            # Qt gives WheelFocus widgets the focus on a wheel turn, before any
            # filter: focus by click or Tab only
            if target.focusPolicy() == Qt.WheelFocus:
                target.setFocusPolicy(Qt.StrongFocus)
            target.installEventFilter(self.guard)
        return super().polish(*given)


def install(app: QApplication, style: str) -> None:
    """The application's style, by its name, with the guard."""
    app.setStyle(GuardingStyle(style))

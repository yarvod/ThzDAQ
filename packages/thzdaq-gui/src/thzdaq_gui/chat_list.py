"""The messages of a chat in a column that scrolls (ChatList): each message a
widget made (make) and laid out at the column's width only once it comes in
sight, so a long chat costs the window what is in sight as it opens, as the
dock's width changes and as it scrolls. A row not made yet stands for the
height rows alike (of its kind) have on average; a row laid out at another
width, for the height it had. What is in sight stays put while rows above it
are made or laid out anew; at the end, the column follows what is added and
what grows there.

Qt's layouts lay out every widget they hold at every width: the column
places its rows itself, at the width of its viewport, and a row's widget
tells it it changed as a widget tells a parent without a layout, by a
LayoutRequest event; rows added in one go are laid out together on the one
LayoutRequest they post, as Qt's layouts are."""

from bisect import bisect_left, bisect_right
from itertools import accumulate
from typing import Callable, Dict, Hashable, List, Optional, Tuple

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QAbstractScrollArea, QWidget, QWidgetItem

MARGIN, SPACING = 4, 6  # around the rows, between them
AHEAD = 100  # pixels laid out past what is in sight, above and below
FOLLOWS = 4  # this close to the end, the column follows what comes
GUESS = 40  # a row's height while no row has been measured
STEP = 20  # pixels a scroll bar's arrow scrolls, as QScrollArea's


def measured(widget: QWidget, width: int) -> int:
    """The height a widget asks for at width, as a box layout gives it."""
    item = QWidgetItem(widget)
    if item.hasHeightForWidth():
        return item.heightForWidth(width)
    return item.sizeHint().height()


class _Row:
    __slots__ = ("widget", "width")

    def __init__(self):
        self.widget: Optional[QWidget] = None  # made once in sight
        self.width = 0  # the width its widget is laid out at


class ChatList(QAbstractScrollArea):
    """Rows added at the end (append) or all cleared; the widget of a row is
    made by make(index) as the row first comes in sight. widget(index): the
    row's widget once made."""

    def __init__(self, make: Callable[[int], QWidget], parent=None):
        super().__init__(parent)
        self.make = make
        self._rows: List[_Row] = []
        # Of each row: its height as measured last (None: not yet), what it is
        self._heights: List[Optional[int]] = []
        self._alikes: List[Hashable] = []
        self._alike: Dict[Hashable, List[int]] = {}  # measured: [pixels, rows]
        self._tops: Optional[List[int]] = None  # until a height changes
        self._placed = range(0)  # the rows shown, in sight
        self._value = 0  # where the rows were placed last, of the scroll bar
        # The row at the top and its pixels above it; None: at the end
        self._anchor: Optional[Tuple[int, int]] = None
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMinimumWidth(0)
        self.viewport().setBackgroundRole(QPalette.NoRole)  # as QScrollArea's
        self.verticalScrollBar().setSingleStep(STEP)

    def count(self) -> int:
        return len(self._rows)

    def widget(self, index: int) -> Optional[QWidget]:
        return self._rows[index].widget

    def widgets(self) -> List[QWidget]:
        """The widgets made, in the rows' order."""
        return [row.widget for row in self._rows if row.widget is not None]

    def append(self, alike: Hashable = None) -> None:
        """A row at the end, its widget made once it comes in sight; alike:
        what it is (rows alike are about as tall)."""
        self._rows.append(_Row())
        self._heights.append(None)
        self._alikes.append(alike)
        self._tops = None
        self._ask()

    def clear(self) -> None:
        for index in self._placed:
            self._rows[index].widget.hide()
        for row in self._rows:
            if row.widget is not None:
                row.widget.deleteLater()
        self._rows, self._heights, self._alikes = [], [], []
        self._tops, self._placed, self._anchor = None, range(0), None
        self._ask()

    def follow(self) -> None:
        """To the end, and following what comes there."""
        self._anchor = None
        self._ask()

    def _ask(self) -> None:
        """A pass of laying out, once the event loop comes to it."""
        QCoreApplication.postEvent(self.viewport(), QEvent(QEvent.LayoutRequest))

    # What makes a pass: a row changed or added, the viewport shown or
    # resized, the person scrolled
    def viewportEvent(self, event) -> bool:
        if event.type() == QEvent.LayoutRequest:
            self._arrange()
            return True
        if event.type() == QEvent.Show:
            self._arrange()
        return super().viewportEvent(event)

    def resizeEvent(self, event) -> None:  # of the viewport
        super().resizeEvent(event)
        self._arrange()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        """What was in sight moves as far as the bar did, whatever height the
        rows coming in sight turn out to have; at the end, it follows."""
        bar = self.verticalScrollBar()
        value = bar.value()
        if value == self._value:
            return  # the pass's own
        if not self._rows or value >= bar.maximum() - FOLLOWS:
            self._anchor = None
        else:
            tops = self._top()
            seen = self._row_at(tops, self._value)  # at the top, measured
            self._anchor = seen, value - tops[seen]
        self._arrange()

    # Heights
    def _guess(self, alike: Hashable) -> int:
        pixels, rows = self._alike.get(alike, (0, 0))
        if not rows:  # none alike measured: all of them
            pixels = sum(found[0] for found in self._alike.values())
            rows = sum(found[1] for found in self._alike.values())
        return round(pixels / rows) if rows else GUESS

    def _top(self) -> List[int]:
        """The top of each row, and past them where the last one's spacing
        ends; worked out anew once a row's height changed."""
        if self._tops is None:
            guesses = {a: self._guess(a) + SPACING for a in set(self._alikes)}
            spaced = [
                guesses[alike] if height is None else height + SPACING
                for height, alike in zip(self._heights, self._alikes)
            ]
            self._tops = list(accumulate(spaced, initial=MARGIN))
        return self._tops

    @staticmethod
    def _extent(tops: List[int]) -> int:
        """The height of all the rows with their margins."""
        return tops[-1] - SPACING + MARGIN if len(tops) > 1 else 0

    def _measure(self, index: int, height: int) -> None:
        found = self._alike.setdefault(self._alikes[index], [0, 0])
        was = self._heights[index]
        if was is None:
            found[1] += 1
        else:
            found[0] -= was
        found[0] += height
        self._heights[index] = height
        self._tops = None

    def _row_at(self, tops: List[int], value: int) -> int:
        return min(max(bisect_right(tops, value) - 1, 0), len(self._rows) - 1)

    # The pass
    def _lay(self, index: int, width: int) -> int:
        """A row in sight: its widget made, shown and laid out at width (its
        own layout and text at once); the height it asks for."""
        row = self._rows[index]
        widget = row.widget
        if widget is None:
            widget = row.widget = self.make(index)
            widget.setParent(self.viewport())
        if widget.isHidden():
            widget.show()
        if row.width != width:
            row.width = width
            widget.resize(width, widget.height())
        return measured(widget, width)

    def _arrange(self) -> None:
        """The rows in sight made and laid out at the viewport's width, the
        anchor where it was (or the end); those that left the sight hidden."""
        viewport = self.viewport()
        if not viewport.isVisible():
            return  # laid out as it is shown
        width = max(viewport.width() - 2 * MARGIN, 1)
        sight = viewport.height()
        shown = set(self._placed)  # and those laid out as the pass goes
        changed = True
        while changed:  # rows measured anew move the rows in sight
            tops = self._top()
            end = max(self._extent(tops) - sight, 0)
            if self._anchor is None:
                value = end
            else:
                index, above = self._anchor
                value = min(max(tops[index] + above, 0), end)
            first = max(bisect_right(tops, value - AHEAD) - 1, 0)
            last = min(bisect_left(tops, value + sight + AHEAD), len(self._rows))
            changed = False
            shown.update(range(first, last))
            for index in range(first, last):
                height = self._lay(index, width)
                if height != self._heights[index]:
                    self._measure(index, height)
                    changed = True
        placed = range(first, last)
        for index in shown.difference(placed):
            self._rows[index].widget.hide()
        self._placed = placed
        for index in placed:
            self._rows[index].widget.setGeometry(
                MARGIN, tops[index] - value, width, self._heights[index]
            )
        self._value = value
        if self._anchor is not None:  # the row at the top: it stays at a new width
            top = self._row_at(tops, value)
            self._anchor = top, value - tops[top]
        # The bar takes the value first where its range holds it: a value it
        # clamped itself would scroll as the person does
        bar = self.verticalScrollBar()
        bar.setPageStep(sight)
        if value <= bar.maximum():
            bar.setValue(value)
            bar.setRange(0, end)
        else:
            bar.setRange(0, end)
            bar.setValue(value)

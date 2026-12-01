"""The form of one of the bench's own measurements (custom.<name>): as a
built-in one's (devices, parameters), with its script a click away (Code),
Rename (its name and title at once) and Delete (its script kept in the
library's history; neither while it runs) and where each plot it declares
is drawn (Graphs: a graph of its own or one of the window's, into= of the
script first). What the script prints during a run goes to the Log tab,
line by line, marked with the measurement.

Saving the script describes it anew: the form follows (after the run, when
one goes on); a script that cannot be described shows why, and its Code.
"""

import logging
from typing import Callable, Dict, Optional, Tuple

import msgspec
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from thzdaq_api.custom import file_name, valid_name
from thzdaq_api.errors import LabError
from thzdaq_api.measurements import PlotInfo, ProcedureInfo, ProcedureSummary

from thzdaq_gui import theme
from thzdaq_gui.collapsible import Collapsible
from thzdaq_gui.docks.measure import MeasureForm, ProcedureBox
from thzdaq_gui.settings import graph_choice_key, settings

logger = logging.getLogger(__name__)

# Opens the script of a measurement (its procedure) at a line (0: where it was)
OpenCode = Callable[[str, int], None]
RENAME, DELETE = "Rename", "Delete"
NAME_ASKED = "Name (custom.<name>):"  # of a measurement of the library
TITLE_ASKED = "Title:"  # the first line of its script's docstring


def last_line(error: str) -> str:
    lines = error.strip().splitlines()
    return lines[-1] if lines else error


class CustomBox(ProcedureBox):
    """A script that cannot be described has no form: the box waits for it.
    Its declared plots go where the dock chose (into)."""

    into: Callable[[PlotInfo], Optional[str]] = staticmethod(lambda plot: plot.into)

    def described(self) -> ProcedureInfo:
        try:
            return super().described()
        except LabError:
            return ProcedureInfo(self.procedure, self.procedure, "", (), (), ())

    def chosen_plots(self, plots):
        return tuple(msgspec.structs.replace(p, into=self.into(p)) for p in plots)


class GraphChoice(QWidget):
    """Where each declared plot is drawn: a graph of its own, or one of the
    window's; remembered, the script's into= first."""

    OWN = "A graph of its own"

    def __init__(self, procedure: str, hub, parent=None):
        super().__init__(parent)
        self.procedure = procedure
        self.hub = hub
        self.form = QFormLayout(self)
        self.combos: Dict[str, QComboBox] = {}  # by the plot's key
        self.plots: Tuple[PlotInfo, ...] = ()
        hub.titles_added.connect(lambda _: self.show_plots(self.plots))
        hub.graph_created.connect(lambda _: self.show_plots(self.plots))

    def show_plots(self, plots) -> None:
        self.plots = tuple(plots)
        while self.form.rowCount():
            self.form.removeRow(0)
        self.combos.clear()
        titles = self.hub.titles()
        for plot in self.plots:
            combo = QComboBox()
            combo.addItem(self.OWN, None)
            for title in titles:
                if title != plot.title:
                    combo.addItem(title, title)
            saved = settings().value(graph_choice_key(self.procedure, plot.key))
            chosen = (saved or None) if saved is not None else plot.into
            index = combo.findData(chosen)
            combo.setCurrentIndex(max(0, index))
            combo.currentIndexChanged.connect(
                lambda _, plot=plot, combo=combo: settings().setValue(
                    graph_choice_key(self.procedure, plot.key),
                    combo.currentData() or "",
                )
            )
            self.form.addRow(plot.title, combo)
            self.combos[plot.key] = combo

    def into(self, plot: PlotInfo) -> Optional[str]:
        combo = self.combos.get(plot.key)
        return plot.into if combo is None else combo.currentData()


class RenameDialog(QDialog):
    """The name of one of the bench's own measurements (its script's,
    custom.<name>) and its title (the first line of its docstring), changed
    in one go; OK once the name is one a file takes and the title is not
    empty."""

    def __init__(self, procedure: str, name: str, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{RENAME} {procedure}")
        self.title_was = title
        self.name = QLineEdit(name)
        self.title = QLineEdit(title)
        form = QFormLayout()
        form.addRow(NAME_ASKED, self.name)
        form.addRow(TITLE_ASKED, self.title)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        for field in (self.name, self.title):
            field.textChanged.connect(self._check)
        self.title.setMinimumWidth(self.fontMetrics().horizontalAdvance("x" * 40))
        self._check()

    def chosen(self) -> Tuple[str, Optional[str]]:
        """The name and the title typed; the title None when it stays."""
        title = " ".join(self.title.text().split())
        return self.name.text().strip(), None if title == self.title_was else title

    def _check(self) -> None:
        name, title = self.name.text().strip(), self.title.text().strip()
        self.ok.setEnabled(valid_name(name) and bool(title))


class CustomMeasureForm(MeasureForm):
    def __init__(self, session, hub, procedure: str, open_code: OpenCode, parent=None):
        self.open_code = open_code
        self.about: Optional[ProcedureSummary] = session.procedure(procedure)
        self.stale = False  # described anew while it ran: reload at its end
        self.script_id: Optional[int] = None  # the script of its last run
        self.unfinished = ""  # printed after its last full line
        super().__init__(session, hub, procedure, parent)
        self.session = session
        self.graphs = GraphChoice(procedure, hub)
        self.graphs_box = Collapsible("Graphs", f"custom/{procedure}/graphs")
        self.graphs_box.addWidget(self.graphs)
        self.layout().addWidget(self.graphs_box)
        self.box.into = self.graphs.into
        scripts = session.scripts
        scripts.runs_changed.connect(self._bind)
        scripts.printed.connect(self._printed)
        self.box.runner.started.connect(self._run_started)
        self.box.runner.running_changed.connect(self._running)
        self._changeable(self.box.runner.running)
        session.procedures_changed.connect(self._described)
        self.show_about()
        self.show_graphs()

    def show_graphs(self) -> None:
        self.graphs.show_plots(self.box.info.plots)
        self.graphs_box.setVisible(bool(self.box.info.plots))

    def make_header(self, about) -> QWidget:
        header = QWidget()
        column = QVBoxLayout(header)
        column.setContentsMargins(0, 0, 0, 0)
        self.titleLabel = QLabel()
        self.titleLabel.setProperty("role", "title")
        column.addWidget(self.titleLabel)
        self.aboutLabel = QLabel()
        self.aboutLabel.setWordWrap(True)
        self.aboutLabel.setProperty("role", "muted")
        column.addWidget(self.aboutLabel)
        row = QHBoxLayout()
        self.btnCode = QPushButton(theme.icon("code-braces"), "Code")
        self.btnCode.setToolTip("Its script, in the editor")
        self.btnCode.clicked.connect(lambda: self.open_code(self.procedure_name, 0))
        row.addWidget(self.btnCode)
        self.btnRename = QPushButton(theme.icon("pencil-outline"), f"{RENAME}…")
        self.btnRename.setToolTip(
            "Another name of the measurement and its script, another title"
        )
        self.btnRename.clicked.connect(self.rename)
        row.addWidget(self.btnRename)
        self.btnDelete = QPushButton(theme.icon("delete-outline"), f"{DELETE}…")
        self.btnDelete.setToolTip("Out of the list; its script is kept")
        self.btnDelete.clicked.connect(self.delete)
        row.addWidget(self.btnDelete)
        row.addStretch()
        column.addLayout(row)
        self.errorLabel = QLabel()
        self.errorLabel.setWordWrap(True)
        self.errorLabel.setStyleSheet(f"color: {theme.BAD};")
        column.addWidget(self.errorLabel)
        return header

    def make_box(self, session, hub, procedure, header):
        self.procedure_name = procedure
        return CustomBox(session, hub, procedure, header=header)

    def show_about(self) -> None:
        about = self.about
        self.titleLabel.setText(about.title if about else self.procedure_name)
        self.aboutLabel.setText(about.description if about else "")
        self.aboutLabel.setVisible(bool(about and about.description))
        error = about.error if about else ""
        self.errorLabel.setText(f"Not described: {last_line(error)}" if error else "")
        self.errorLabel.setToolTip(error)
        self.errorLabel.setVisible(bool(error))

    # Described anew
    def _described(self) -> None:
        """The library changed: described anew (its form is not in the
        summary, and the daemon keeps descriptions by the script's hash)."""
        about = self.session.procedure(self.procedure_name)
        if about is None:
            return  # its form goes
        self.about = about
        if self.box.runner.running:
            self.stale = True
        else:
            self._reload()

    def _reload(self) -> None:
        self.stale = False
        self.show_about()
        self.box.reload()
        self.show_graphs()

    # Renamed or deleted (not while it runs: the daemon refuses)
    @property
    def script(self) -> str:
        return file_name(self.procedure_name)

    def rename(self) -> None:
        title = self.about.title if self.about else self.procedure_name
        dialog = RenameDialog(self.procedure_name, self.script, title, self)
        if dialog.exec() != QDialog.Accepted:
            return
        to, title = dialog.chosen()
        if to == self.script and title is None:
            return
        try:
            self.session.rename_custom(self.script, to, title)
        except LabError as e:
            QMessageBox.warning(self, RENAME, str(e))

    def delete(self) -> None:
        title = self.about.title if self.about else self.procedure_name
        answer = QMessageBox.question(
            self, f"{DELETE} {self.procedure_name}",
            f"Delete the measurement {title}? It leaves the list; its script"
            " goes into the history of the library, to be moved back from there.",
        )  # fmt: skip
        if answer != QMessageBox.Yes:
            return
        try:
            deleted = self.session.delete_custom(self.script)
        except LabError as e:
            QMessageBox.warning(self, DELETE, str(e))
            return
        logger.info(
            "%s deleted, its script kept in %s", deleted.procedure, deleted.path
        )

    def _changeable(self, running: bool) -> None:
        for button in (self.btnRename, self.btnDelete):
            button.setEnabled(not running)

    def _running(self, running: bool) -> None:
        self._changeable(running)
        if not running:
            self._flush()
            if self.stale:
                self._reload()

    # What its script prints, to the log
    def _run_started(self, measurement) -> None:
        self.script_id = None
        self.unfinished = ""
        self._bind()

    def _bind(self) -> None:
        run = self.box.runner.run
        if self.script_id is not None or run is None:
            return
        found = self.session.scripts.of_measurement(run.id)
        if found is not None:
            self.script_id = found.id
            self._lines(self.session.scripts.output(found.id))

    def _printed(self, id: int, text: str) -> None:
        if id == self.script_id:
            self._lines(text)

    def _lines(self, text: str) -> None:
        """Full lines to the log; the rest waits for its end."""
        *lines, self.unfinished = (self.unfinished + text).split("\n")
        for line in lines:
            self.box.note(line)

    def _flush(self) -> None:
        if self.unfinished:
            self.box.note(self.unfinished)
            self.unfinished = ""

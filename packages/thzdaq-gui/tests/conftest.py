import gc
import os
import shutil
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

EXAMPLE = Path(__file__).parents[3] / "stations" / "2sb.example.yaml"

# tests import EXAMPLE from here; lab_helpers from the tests of core, served
# from those of the daemon
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "thzdaq-core" / "tests"))
sys.path.insert(0, str(Path(__file__).parents[2] / "thzdaq-daemon" / "tests"))


@pytest.fixture(scope="session", autouse=True)
def completion_cache(tmp_path_factory):
    """Jedi's parser cache belongs to the tests, not the person's profile."""
    import jedi

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            jedi.settings, "cache_directory", str(tmp_path_factory.mktemp("jedi"))
        )
        yield


@pytest.fixture(autouse=True)
def daemons(tmp_path, monkeypatch):
    """A process a test starts (a script of the library, a console's kernel) finds
    its daemon by the environment: in a folder of the test, never a daemon of
    this machine, a person's bench; none is started there unless the test
    starts it."""
    from thzdaq_api.host import DIR_ENV, NO_AUTOSTART_ENV

    monkeypatch.setenv(DIR_ENV, str(tmp_path / "daemons"))
    monkeypatch.setenv(NO_AUTOSTART_ENV, "1")


@pytest.fixture(scope="session")
def app(tmp_path_factory):
    # Settings go to a temporary INI file, never to the registry
    from thzdaq_gui import settings

    settings.use_file(tmp_path_factory.mktemp("settings") / "settings.ini")
    application = QApplication.instance() or QApplication([])
    from thzdaq_gui import theme

    theme.apply(application)
    return application


@pytest.fixture(autouse=True)
def freed(app):
    """Frees what a test deleted, after it (and when the test calls it), in
    the GUI thread: Qt deletes an object deleted outside of an event (a
    closed window, a session) only in an event loop, and the tests run none;
    then the collector frees the Python side of the deleted widgets
    (pyqtgraph's menus have no parent), held in cycles through their signals."""

    def free():
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        gc.collect()

    yield free
    free()


@pytest.fixture(autouse=True)
def exit_answer(monkeypatch):
    """Closing a window asks (layout, dump); tests answer Exit with the defaults.

    A test sets exit_answer["result"] or the checkbox states to answer otherwise.
    """
    from PySide6.QtWidgets import QDialog

    answer = {"result": QDialog.Accepted, "store": None, "dump": None, "stop": None}

    def exec_(dialog):
        for key, check in (
            ("store", dialog.storeState),
            ("dump", dialog.dumpData),
            ("stop", dialog.stopDaemon),
        ):
            if answer[key] is not None:
                check.setChecked(answer[key])
        return answer["result"]

    monkeypatch.setattr("thzdaq_gui.exit_dialog.ExitDialog.exec", exec_)
    return answer


@pytest.fixture(autouse=True)
def keys():
    """Keys of the assistant's providers go to a keyring in memory, never to
    the system's."""
    import keyring
    from keyring.backend import KeyringBackend

    class Memory(KeyringBackend):
        priority = 1

        def __init__(self):
            super().__init__()
            self.kept = {}

        def get_password(self, service, username):
            return self.kept.get((service, username))

        def set_password(self, service, username, password):
            self.kept[(service, username)] = password

        def delete_password(self, service, username):
            from keyring.errors import PasswordDeleteError

            if self.kept.pop((service, username), None) is None:
                raise PasswordDeleteError(username)

    before = keyring.get_keyring()
    memory = Memory()
    keyring.set_keyring(memory)
    yield memory
    keyring.set_keyring(before)


@pytest.fixture
def model():
    """A model's server on localhost answering what a test scripts."""
    from model_server import ModelServer

    server = ModelServer()
    yield server
    server.close()


@pytest.fixture
def wait(app):
    def wait_until(predicate, timeout: float = 5.0):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                raise AssertionError("condition not reached in time")
            app.processEvents()
            time.sleep(0.005)
        app.processEvents()

    return wait_until


@pytest.fixture
def profile(tmp_path):
    """A copy of the 2SB example: tests that edit it save to the copy."""
    path = tmp_path / "bench.yaml"
    shutil.copy(EXAMPLE, path)
    return path


@pytest.fixture
def bench(profile):
    """The simulated bench of the tests' lab: tests look at its instruments."""
    from thzdaq_api.lanes import Lanes
    from thzdaq_core.adapters.yaml_profiles import load_station
    from thzdaq_core.application.bench import Bench
    from thzdaq_core.domain.station.station import Station

    station = Station(
        load_station(profile), pause=time.sleep, simulate=True, lively=False
    )  # exact simulated values
    bench = Bench(station, Lanes(), str(profile))
    yield bench
    bench.lanes.stop()
    bench.station.close()


@pytest.fixture
def connect(bench, tmp_path):
    """What the session connects to: the bench's use cases in this process
    (LocalLab), called as the daemon serves them; it outlives a session, as a
    daemon outlives its window."""
    from thzdaq_api.measurements import DATA
    from thzdaq_core.adapters.json_store import MeasurementStore
    from thzdaq_api.custom import LIBRARY
    from thzdaq_core.adapters.library import FolderLibrary
    from thzdaq_core.adapters.processes import Processes
    from thzdaq_core.adapters.yaml_profiles import YamlProfiles
    from thzdaq_core.application.assembly import assemble
    from thzdaq_core.application.local import LocalControl, LocalLab
    from thzdaq_core.application.workspaces import Workspaces

    workspaces = Workspaces(tmp_path, tmp_path / DATA, MeasurementStore)
    assembled = assemble(
        bench, workspaces, YamlProfiles(), LocalControl(True), Processes(),
        FolderLibrary(tmp_path / LIBRARY),
    )  # fmt: skip
    yield lambda simulate, origin="gui", kind="gui", window="": LocalLab(
        assembled, origin, kind, window
    )
    assembled.close()


@pytest.fixture
def reachable(connect, profile):
    """The tests' bench served over HTTP as well, its host file in the test's
    folder of daemons: a process the test starts (a script of the library,
    thzdaq agent-setup) reaches it as it reaches a daemon."""
    from served import serve
    from thzdaq_api.host import DaemonFiles, write_host
    from thzdaq_daemon.server import Clients

    server, host = serve(connect(True).assembled, Clients(), str(profile))
    write_host(DaemonFiles.of(True), host)
    yield host
    server.stop()


@pytest.fixture
def new_session(app, tmp_path, connect):
    """Sessions of the program (started again after its window closed),
    shut down and deleted after the test."""
    from thzdaq_gui.session import Session

    made = []

    def started():
        session = Session(connect, tmp_path)
        session.open(True)
        made.append(session)
        return session

    yield started
    for session in made:
        session.shutdown()
        session.deleteLater()


@pytest.fixture
def session(new_session):
    return new_session()


@pytest.fixture
def window(session, tmp_path):
    from thzdaq_gui.main_window import MainWindow

    window = MainWindow(
        session,
        str(tmp_path / "settings.ini"),
        restore_layout=False,
        check_updates=False,
    )
    window.show()
    yield window
    if window.isVisible():
        # A failed assertion may leave an unsaved editor; teardown cannot ask.
        from PySide6.QtWidgets import QMessageBox

        with pytest.MonkeyPatch.context() as closing:
            closing.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
            window.close()

"""A translation stage's dock (StageGroup) on a simulated stage that moves in
time, and the options of a driver in Setup."""

import pytest
from PySide6.QtWidgets import QMessageBox
from thzdaq_api.station import (
    OPTION_FOLDER,
    OPTION_NUMBER,
    OPTION_TEXT,
    DriverInfo,
    OptionInfo,
)
from thzdaq_core.adapters.yaml_profiles import load_station

from thzdaq_gui.docks.devices import ActionsGroup
from thzdaq_gui.docks.setup import InstrumentDialog
from thzdaq_gui.docks.stage import StageGroup

MM = 1e-3

PROFILE = """\
version: 2
name: fts
instruments:
  stage_1:
    driver: sim.stage
    title: Mirror stage
    sim_options: {speed: 0.02, acceleration: 1.0}
"""


@pytest.fixture
def profile(tmp_path):
    """A bench of one stage: 10 mm take it about half a second."""
    path = tmp_path / "fts.yaml"
    path.write_text(PROFILE)
    return path


@pytest.fixture
def dock(window):
    return window.docks["device:stage_1"].widget()


@pytest.fixture
def group(dock) -> StageGroup:
    return dock.stage


@pytest.fixture
def stage(bench):
    return bench.station.instrument("stage_1")


def still_at(group, stage, position):
    model = group.model
    return (
        not stage.is_moving()
        and stage.get_position() == pytest.approx(position, abs=1e-9)
        and model.position == pytest.approx(position, abs=1e-9)
        and model.moving is False
        and not model.following
    )


def test_the_group_shows_what_a_stage_is_and_no_panel_repeats_it(dock, group):
    keys = [q.key for panel in dock.panels for q in panel.quantities]
    assert "position" not in keys and "moving" not in keys
    motion = dock.panels[1]
    assert motion.config and set(motion.fields) == {"speed", "acceleration"}
    assert motion.parent() is group  # how it moves: in the stage's group
    assert not [g for g in dock.findChildren(ActionsGroup)]  # stop, zero, jog: here
    assert group.go_to.prefix.symbol() == "mm"
    assert group.btnStop.text() == "Stop" and group.btnZero.text() == "Set zero"


def test_go_sends_it_and_the_readout_follows_until_it_stops(group, stage, wait):
    model = group.model
    wait(lambda: model.moving is False)  # read as it opens
    assert group.readout.text() == "0.0000 mm" and group.state.text() == "Idle"
    group.go_to.set_value(10 * MM)
    group.go()
    wait(lambda: model.moving)
    assert group.state.text() == "Moving → 10.0000 mm"
    assert model.following and not model.monitoring
    wait(lambda: still_at(group, stage, 10 * MM))
    assert group.readout.text() == "10.0000 mm" and group.state.text() == "Idle"


def test_steps_add_up_from_where_it_was_sent(group, stage, wait):
    wait(lambda: group.model.position is not None)
    group.step_size.set_value(1 * MM)
    group.step(1)
    group.step(1)  # from the target of the first, not from where it is read
    wait(lambda: still_at(group, stage, 2 * MM))
    group.readout.stepped.emit(-1)  # ← with the readout focused
    wait(lambda: still_at(group, stage, 1 * MM))


def test_a_jog_runs_while_held_and_stops_as_released(group, stage, wait):
    group.btnJogForward.pressed.emit()
    wait(lambda: stage.is_moving())
    assert group.model.jogging == 1 and group.state.text() == "Jogging →"
    group.btnJogForward.released.emit()
    wait(lambda: not stage.is_moving() and not group.model.following)
    assert group.model.jogging == 0 and group.model.target is None
    assert stage.get_position() > 0


def test_stop_ends_a_move_short_and_steps_go_from_where_it_stands(group, stage, wait):
    group.go_to.set_value(20 * MM)
    group.go()
    wait(lambda: stage.is_moving())
    group.btnStop.click()
    wait(lambda: not stage.is_moving() and group.model.moving is False)
    stood = stage.get_position()
    assert 0 < stood < 20 * MM and group.model.base() == pytest.approx(stood)


def test_a_move_stopped_at_an_end_switch_steps_from_where_it_stands(group, stage, wait):
    end = stage.travel[1]
    group.go_to.set_value(end + 5 * MM)  # beyond the end switch
    group.go()
    wait(lambda: still_at(group, stage, end))
    assert group.model.base() == pytest.approx(end)  # not the target it missed


def test_set_zero_asks_and_makes_where_it_stands_zero(group, stage, wait, monkeypatch):
    group.go_to.set_value(3 * MM)
    group.go()
    wait(lambda: still_at(group, stage, 3 * MM))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
    group.btnZero.click()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    group.btnZero.click()
    wait(lambda: group.readout.text() == "0.0000 mm")
    assert stage.get_position() == 0 and group.model.target is None


def test_monitor_reads_it_all_the_time_until_unticked(group, wait):
    model = group.model
    group.interval.setValue(0.05)
    group.monitor.setChecked(True)
    wait(lambda: model.device._poll is not None)
    assert model.monitoring and model.interval == 0.05
    reads = []
    model.changed.connect(lambda: reads.append(model.position))
    wait(lambda: len(reads) >= 3)  # standing still, read all the same
    group.monitor.setChecked(False)
    assert not model.monitoring and model.device._poll is None


def test_speed_is_written_and_kept_in_the_profile(dock, stage, profile, wait):
    motion = dock.panels[1]
    motion.fields["speed"].set_value(0.03)
    motion.apply(motion.by_key["speed"])
    wait(lambda: stage.get_speed() == 0.03)
    wait(lambda: load_station(profile).instruments["stage_1"].settings == {
        "speed": 0.03
    })  # fmt: skip


def test_a_closed_dock_ends_a_jog(window, group, stage, wait):
    window.docks.open("device:stage_1")
    wait(lambda: group.isVisible())
    group.btnJogBack.pressed.emit()
    wait(lambda: stage.is_moving())
    window.docks.toggle("device:stage_1")  # closed while the button was held
    assert group.model.jogging == 0
    wait(lambda: not stage.is_moving())
    assert stage.get_position() > -10 * MM  # stopped, not at its end switch


# Driver options in Setup
LIBRARY = OptionInfo("ximc", "XIMC library", OPTION_FOLDER, help="the folder of ximc")
STEP = OptionInfo("step_size", "Step", OPTION_NUMBER, unit="m", default=2.5e-6)
PORT_NAME = OptionInfo("name", "Name", OPTION_TEXT)


@pytest.fixture
def drivers(session, monkeypatch):
    """The lab's drivers and one with options."""
    known = dict(session.drivers())
    known["test.stage"] = DriverInfo(
        "test.stage", "A stage with options", "stage", ("LinearStage",),
        options=(LIBRARY, STEP, PORT_NAME),
    )  # fmt: skip
    monkeypatch.setattr(session, "drivers", lambda: known)
    return known


def test_a_driver_without_options_shows_none(app, session, drivers):
    dialog = InstrumentDialog(session, lambda *a: None)
    dialog.driver.setCurrentIndex(dialog.driver.findData("rs.nrx"))
    assert dialog.options_box.isHidden()
    assert "options" not in dialog.instrument()


def test_options_of_a_new_instrument_go_into_its_entry(
    app, session, drivers, monkeypatch, tmp_path
):
    dialog = InstrumentDialog(session, lambda *a: None)
    dialog.driver.setCurrentIndex(dialog.driver.findData("test.stage"))
    assert not dialog.options_box.isHidden()
    editors = dialog.options.editors
    assert editors["step_size"].get() == 2.5e-6  # its default
    monkeypatch.setattr(
        session.folders, "open_folder", lambda parent, kind, title: tmp_path
    )
    browse = editors["ximc"].widget.findChildren(type(dialog.recommended))[0]
    browse.click()
    assert editors["ximc"].get() == str(tmp_path)
    # A default left as it is stays the driver's
    assert dialog.instrument()["options"] == {"ximc": str(tmp_path)}
    editors["step_size"].set(5e-6)
    editors["name"].set("axis X")
    assert dialog.instrument()["options"] == {
        "ximc": str(tmp_path), "step_size": 5e-6, "name": "axis X",
    }  # fmt: skip


def test_editing_shows_the_options_and_keeps_those_not_described(
    app, session, drivers, monkeypatch
):
    from thzdaq_api.station import StationProfile

    entry = {
        "driver": "test.stage",
        "title": "Mirror",
        "connection": {"kind": "serial", "serial_port": "COM4"},
        "options": {"ximc": "/opt/ximc", "step_size": 2.5e-6, "speedy": True},
    }
    profile = StationProfile("bench", None, False, {"instruments": {"stage_1": entry}})
    monkeypatch.setattr(session, "profile", lambda: profile)
    dialog = InstrumentDialog(session, lambda *a: None, "stage_1")
    editors = dialog.options.editors
    assert editors["ximc"].get() == "/opt/ximc" and editors["step_size"].get() == 2.5e-6
    editors["ximc"].set("")  # emptied: the driver is told nothing
    options = dialog.instrument()["options"]
    assert options == {"step_size": 2.5e-6, "speedy": True}

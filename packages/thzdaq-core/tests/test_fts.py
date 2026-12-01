"""The FTS measurement on a simulated bench: a fast simulated stage moves the
mirror, the simulated lock-in sees the interferogram of a band at 350 GHz."""

import time

import pytest
from lab_helpers import wait_for
from thzdaq_api.measurement_file import CANCELLED, COMPLETED, FAILED
from thzdaq_core.application.runner import MeasurementRunner
from thzdaq_core.domain.errors import ProcedureError
from thzdaq_core.domain.measurements.procedures import fts
from thzdaq_core.domain.measurements.procedures.fts import MEAN, FtsScan
from thzdaq_core.domain.station.config import InstrumentConfig, StationConfig
from thzdaq_core.domain.station.station import Station
from thzdaq_instruments.quantities import POSITION

STAGE, LOCK_IN = "stage_1", "lock_in_1"
DEVICES = {"stage": STAGE, "detector": LOCK_IN}
# A stage that moves 25 µm in a fraction of a millisecond
FAST = {"speed": 1.0, "acceleration": 1e3}
QUICK = {"settle_time": 0, "first_point_delay": 0}


@pytest.fixture
def station():
    config = StationConfig(
        name="fts",
        instruments={
            STAGE: InstrumentConfig("sim.stage", sim_options=FAST),
            LOCK_IN: InstrumentConfig("sim.lock_in"),
        },
    )
    with Station(config, pause=time.sleep, simulate=True) as station:
        yield station


def run(station, procedure):
    runner = MeasurementRunner(station)
    return runner.run(procedure, devices=DEVICES), runner


def settled(station) -> float:
    stage = station.instrument(STAGE)
    wait_for(lambda: not stage.is_moving())
    return stage.get_position()


def test_the_lock_in_sees_the_interferogram_of_the_simulated_stage(station):
    stage, lock_in = station.instrument(STAGE), station.instrument(LOCK_IN)
    at_zero = lock_in.read_lock_in().x
    stage.move_to(5e-3)
    settled(station)
    assert at_zero == pytest.approx(1.5 * lock_in.read_lock_in().x)


def test_a_scan_records_the_interferogram_and_its_spectrum(station):
    procedure = FtsScan(position=(-1e-3, 1e-3, 81), **QUICK)
    dataset, _ = run(station, procedure)
    assert dataset.status == COMPLETED, dataset.error
    points = dataset.records(fts.INTERFEROGRAM)
    assert len(points) == 81
    assert [p[POSITION.key] for p in points] == pytest.approx(
        procedure.position.values()
    )
    # The brightest fringe is at zero path difference
    brightest = max(points, key=lambda p: p["signal"])
    assert brightest[POSITION.key] == pytest.approx(0, abs=1e-9)
    spectrum = dataset.records(fts.SPECTRUM)
    assert {s[fts.PASS] for s in spectrum} == {1}
    resolution = dataset.results["resolution"]
    assert dataset.results["peak_frequency"] == pytest.approx(350e9, abs=resolution)
    assert dataset.results["nyquist_frequency"] == pytest.approx(
        299_792_458 / (4 * 25e-6)
    )


def test_passes_are_averaged(station):
    dataset, _ = run(station, FtsScan(position=(-1e-3, 1e-3, 21), passes=2, **QUICK))
    assert dataset.status == COMPLETED, dataset.error
    assert len(dataset.records(fts.INTERFEROGRAM)) == 42
    passes = [s[fts.PASS] for s in dataset.records(fts.SPECTRUM)]
    assert sorted(set(passes), key=str) == sorted({1, 2, MEAN}, key=str)
    assert passes.count(MEAN) == passes.count(1) == 11


def test_the_stage_goes_back_where_it_was(station):
    station.instrument(STAGE).move_to(0.5e-3)
    settled(station)
    dataset, _ = run(station, FtsScan(position=(-1e-3, 1e-3, 9), **QUICK))
    assert dataset.status == COMPLETED, dataset.error
    assert settled(station) == pytest.approx(0.5e-3)


def test_cancel_stops_the_stage_and_sends_it_back(station):
    stage, lock_in = station.instrument(STAGE), station.instrument(LOCK_IN)
    stops, reads, runner = [], [], MeasurementRunner(station)
    read, stop = lock_in.read_lock_in, stage.stop

    def read_and_cancel():
        reads.append(1)
        if len(reads) == 5:
            runner.cancel()
        return read()

    lock_in.read_lock_in = read_and_cancel
    stage.stop = lambda: (stops.append(1), stop())
    dataset = runner.run(FtsScan(position=(-1e-3, 1e-3, 41), **QUICK), devices=DEVICES)
    assert dataset.status == CANCELLED
    assert len(dataset.records(fts.INTERFEROGRAM)) == 5
    assert not dataset.records(fts.SPECTRUM)
    assert stops == [1]
    assert settled(station) == pytest.approx(0)


def test_a_stage_that_does_not_stop_fails_the_run(station, monkeypatch):
    monkeypatch.setattr(fts, "STOP_MARGIN", 0.0)
    station.instrument(STAGE).is_moving = lambda: True
    dataset, _ = run(station, FtsScan(position=(-1e-3, 1e-3, 9), **QUICK))
    assert dataset.status == FAILED
    assert "has not stopped" in dataset.error


def test_the_limits_are_checked_one_step_before_the_start():
    procedure = FtsScan(position=(0.0, 1e-3, 5))
    assert procedure.planned() == [("stage", POSITION.key, (-0.25e-3, 1e-3))]


def test_a_spectrum_needs_enough_positions():
    with pytest.raises(ProcedureError, match="4 or more"):
        FtsScan(position=(0.0, 1e-3, 3)).validate()
    with pytest.raises(ProcedureError, match="same"):
        FtsScan(position=(1e-3, 1e-3, 5)).validate()


def test_travel_time():
    # Too short to reach the speed: up and down at once
    assert fts.travel_time(1e-3, 1.0, 1e3) == pytest.approx(2e-3)
    # Up to the speed, on at it, down again
    assert fts.travel_time(5e-3, 2e-3, 1e-2) == pytest.approx(2.5 + 0.2)

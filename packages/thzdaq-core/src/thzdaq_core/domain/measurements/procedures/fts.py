"""A Fourier transform spectrometer: the mirror stepped along its travel, the
lock-in read at each position (the interferogram), and its spectrum after
each pass."""

import math
from typing import List, Sequence, Tuple

from thzdaq_analysis.fts import (
    MIN_POINTS,
    WINDOWS,
    mean_interferogram,
    nyquist,
    resolution,
    spectrum,
)
from thzdaq_api.leases import EXCLUSIVE, READ
from thzdaq_api.measurement_file import Column
from thzdaq_api.measurements import PlotInfo, plot_caption
from thzdaq_api.procedures import FTS_SIGNAL_VS_POSITION
from thzdaq_instruments.capabilities import LinearStage, LockInAmplifier
from thzdaq_instruments.quantities import POSITION
from thzdaq_instruments.units import GHZ, MV

from thzdaq_core.domain.errors import ProcedureError
from thzdaq_core.domain.measurements.procedure import Procedure
from thzdaq_core.domain.measurements.procedures.common import (
    FREQUENCY_GHZ,
    FirstPointDelay,
    Group,
    SettleTime,
)
from thzdaq_core.domain.parameters import (
    ChoiceParameter,
    FloatParameter,
    IntParameter,
    SweepParameter,
)

MM = 1e-3  # m
INTERFEROGRAM, SPECTRUM = "interferogram", "spectrum"
PASS = "pass"  # the column of the pass a record belongs to
MEAN = "mean"  # the pass of the spectrum of all passes averaged
# The lock-in output the interferogram is made of: its field of LockInReading
SIGNALS = {"R": "r", "X": "x"}
POLL = 0.01  # s between asking a moving stage whether it has stopped
PREVIEW_EVERY = 0.5  # s at least between previews of the spectrum of a pass
STOP_MARGIN = 5.0  # s a move may take over twice the time it should


def travel_time(distance: float, speed: float, acceleration: float) -> float:
    """s a stage takes over a distance from rest to rest: up to speed, on at
    it, down again (or up and down at once on a short distance)."""
    if distance <= speed * speed / acceleration:
        return 2 * math.sqrt(distance / acceleration)
    return distance / speed + speed / acceleration


class FtsScan(Procedure):
    name = FTS_SIGNAL_VS_POSITION
    title = "FTS interferogram"
    description = (
        "Step the mirror of a Fourier transform spectrometer and read the "
        "lock-in at each position: the interferogram, and its spectrum."
    )
    guide = (
        "The interferogram of the source on the detector of a Fourier transform "
        "spectrometer, and its spectrum. First find zero path difference (the "
        "brightest fringe) and set the stage's zero there (Set zero in its dock). "
        "Choose the step for the highest frequency to see: the Nyquist frequency "
        "is c / (2 × path factor × step), so 25 µm of mirror gives 3 THz with a "
        "Michelson; choose the span for the resolution: c / (path factor × span), "
        "6 mm of mirror gives 25 GHz. The settle time is 3–5 time constants of "
        "the lock-in, the first point delay longer (the lock-in starts from "
        "elsewhere). A pass goes to the first position from one step before it, "
        "then steps forward, so every point is reached from the same side; each "
        "pass starts there again. The spectrum of a pass is drawn as it ends, "
        "that of the passes averaged after the last. Look at the interferogram: "
        "a symmetric burst around zero, no steps or drift; the spectrum: the "
        "source's band well below the Nyquist frequency (results: peak "
        "frequency, resolution, Nyquist frequency). At the end the stage goes "
        "back where it was."
    )
    requires = {"stage": LinearStage, "detector": LockInAmplifier}
    slot_titles = {"stage": "Mirror stage", "detector": "Lock-in"}
    slot_modes = {"stage": EXCLUSIVE, "detector": READ}
    table_titles = {INTERFEROGRAM: "Interferogram", SPECTRUM: "Spectrum"}
    columns = {
        PASS: Column(PASS, "Pass"),
        POSITION.key: Column(POSITION.key, "Mirror position", "m"),
        "signal": Column("signal", "Signal", "V"),
        "x": Column("x", "X", "V"),
        "y": Column("y", "Y", "V"),
        "amplitude": Column("amplitude", "Amplitude", "V"),
    }
    plots = (
        PlotInfo(
            INTERFEROGRAM, "Interferogram", INTERFEROGRAM, POSITION.key, "signal",
            x_label="Mirror position, mm", y_label="Signal, mV",
            x_scale=MM, y_scale=MV, group_by=(PASS,),
            caption=plot_caption("S–x", "Lock-in signal (mirror position)"),
        ),
        PlotInfo(
            SPECTRUM, "FTS spectrum", SPECTRUM, "frequency", "amplitude",
            x_label=FREQUENCY_GHZ, y_label="Amplitude, mV",
            x_scale=GHZ, y_scale=MV, group_by=(PASS,),
            caption=plot_caption("A–f", "Spectrum (frequency)"),
        ),
    )  # fmt: skip

    position = SweepParameter(
        "Mirror position",
        default=(-1 * MM, 5 * MM, 241),
        unit="m",
        display_unit="mm",
        display_scale=MM,
        applies=("stage", POSITION.key),
        help="From zero path difference (the stage's zero), first to last",
        group=Group.STAGE,
    )
    passes = IntParameter(
        "Passes",
        default=1,
        minimum=1,
        maximum=1000,
        help="Scans over the same positions; their spectra are averaged",
        group=Group.STAGE,
    )
    signal = ChoiceParameter(
        "Signal",
        tuple(SIGNALS),
        default="R",
        help="The lock-in output the interferogram is made of",
        group=Group.DETECTOR,
    )
    settle_time = SettleTime(0.3)
    first_point_delay = FirstPointDelay(1.2)
    path_factor = FloatParameter(
        "Path difference per mirror travel",
        default=2.0,
        minimum=0.1,
        maximum=10.0,
        help=(
            "2 when the beam goes to the mirror and back (a Michelson, a "
            "Martin–Puplett with a roof mirror)"
        ),
        group=Group.SPECTRUM,
    )
    window = ChoiceParameter(
        "Apodization",
        WINDOWS,
        default=WINDOWS[0],
        help="How the interferogram is weighted towards its ends",
        group=Group.SPECTRUM,
    )

    def check(self) -> List[str]:
        if self.position.points < MIN_POINTS:
            return [f"a spectrum needs {MIN_POINTS} or more mirror positions"]
        if self.position.start == self.position.stop:
            return ["the first and the last mirror positions are the same"]
        return []

    def estimate_steps(self) -> int:
        return self.position.points * self.passes

    def planned(self) -> List[Tuple[str, str, Tuple[float, ...]]]:
        """One step before the first position too: a pass starts from there."""
        sweep = self.position
        return [("stage", POSITION.key, (sweep.start - sweep.step, sweep.stop))]

    def run(self, ctx) -> None:
        stage = ctx["stage"]
        targets = self.position.values()
        passes: List[List[float]] = []
        try:
            for number in range(1, self.passes + 1):
                passes.append(self._pass(ctx, stage, ctx["detector"], targets, number))
                self._spectrum(ctx, targets, passes[-1], number)
                ctx.preview(SPECTRUM, ())  # the pass's own spectrum is kept now
        except BaseException:
            stage.stop()
            raise
        if len(passes) > 1:
            self._spectrum(ctx, targets, mean_interferogram(passes), MEAN)

    def _pass(self, ctx, stage, detector, targets: Sequence[float], number: int):
        """The interferogram of one pass: the signal at each target. Its
        spectrum so far is previewed as it goes, at most every PREVIEW_EVERY."""
        motion = stage.get_speed(), stage.get_acceleration()
        self._move(ctx, stage, targets[0] - self.position.step, *motion)
        signals = []
        previewed = None  # when the spectrum was previewed last
        for index, target in enumerate(targets):
            ctx.check_cancel()
            self._move(ctx, stage, target, *motion)
            ctx.sleep(self.settle_time if index else self.first_point_delay)
            reading = detector.read_lock_in()
            signal = getattr(reading, SIGNALS[self.signal])
            signals.append(signal)
            ctx.record(
                INTERFEROGRAM,
                **{PASS: number, POSITION.key: stage.get_position()},
                signal=signal,
                x=reading.x,
                y=reading.y,
            )
            ctx.progress()
            now = ctx.monotonic()
            due = previewed is None or now - previewed >= PREVIEW_EVERY
            if len(signals) >= MIN_POINTS and due:
                previewed = now
                so_far = spectrum(
                    targets[: len(signals)], signals, self.path_factor, self.window
                )
                ctx.preview(SPECTRUM, self._rows(so_far, number))
        return signals

    @staticmethod
    def _move(ctx, stage, target: float, speed: float, acceleration: float) -> None:
        """Move the stage to target and wait until it stops; ProcedureError
        when it has not after twice the time it should take and a margin."""
        expected = travel_time(abs(target - stage.get_position()), speed, acceleration)
        started = ctx.monotonic()
        stage.move_to(target)
        ctx.sleep(expected)
        limit = 2 * expected + STOP_MARGIN
        while stage.is_moving():
            if ctx.monotonic() - started > limit:
                raise ProcedureError(
                    f"the stage has not stopped at {target / MM:g} mm in {limit:.1f} s"
                )
            ctx.sleep(POLL)

    def _spectrum(self, ctx, targets: Sequence[float], signals, number) -> None:
        """The spectrum of a pass (or of the mean of passes) and the results."""
        found = spectrum(targets, signals, self.path_factor, self.window)
        ctx.records(SPECTRUM, self._rows(found, number))
        ctx.result("peak_frequency", found.peak())
        span = self.position.stop - self.position.start
        ctx.result("resolution", resolution(span, self.path_factor))
        ctx.result("nyquist_frequency", nyquist(self.position.step, self.path_factor))

    @staticmethod
    def _rows(found, number) -> List[dict]:
        """The records of a spectrum: one per frequency, of a pass (or the mean)."""
        return [
            {PASS: number, "frequency": float(f), "amplitude": float(a)}
            for f, a in zip(found.frequency, found.amplitude)
        ]
